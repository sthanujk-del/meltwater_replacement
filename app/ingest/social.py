"""Social collection.
- Facebook / Instagram / TikTok via Bright Data Web Scraper API (async: trigger -> progress -> snapshot download).
  Serverless-friendly: one run triggers snapshots, later runs poll and download them.
- YouTube via YouTube Data API v3 (uploads playlist + video stats + a few keyword searches + top comments).
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone

import httpx

from .. import config, spend
from ..db import q, x
from .common import Deduper, guess_language, health, insert_item, update_metrics

log = logging.getLogger(__name__)

BD = "https://api.brightdata.com/datasets/v3"
YT = "https://www.googleapis.com/youtube/v3"

DATASETS = {
    "facebook": lambda: config.BD_DATASET_FACEBOOK_POSTS,
    "instagram": lambda: config.BD_DATASET_INSTAGRAM_POSTS,
    "tiktok": lambda: config.BD_DATASET_TIKTOK_POSTS,
}
# "discover posts by profile URL" method name differs per scraper (Bright Data docs, Dec 2026)
DISCOVER_BY = {"facebook": "url", "instagram": "url", "tiktok": "profile_url"}


def _bd_headers():
    return {"Authorization": f"Bearer {config.BRIGHTDATA_API_KEY}", "Content-Type": "application/json"}


def _first(d, *keys, default=None):
    for k in keys:
        v = d.get(k) if isinstance(d, dict) else None
        if v not in (None, "", []):
            return v
    return default


def _int(v):
    try:
        if isinstance(v, str):
            v = v.replace(",", "").strip()
            mult = 1
            if v[-1:].upper() == "K":
                mult, v = 1000, v[:-1]
            elif v[-1:].upper() == "M":
                mult, v = 1_000_000, v[:-1]
            return int(float(v) * mult)
        return int(v) if v is not None else None
    except (ValueError, TypeError):
        return None


def _date(v):
    if not v:
        return None
    if isinstance(v, (int, float)) or (isinstance(v, str) and v.isdigit()):
        try:
            ts = float(v)
            return datetime.fromtimestamp(ts / 1000 if ts > 1e11 else ts, tz=timezone.utc)
        except (ValueError, OverflowError):
            return None
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None


def normalise_record(platform, r):
    """Map a Bright Data post record (field names differ per scraper) to our item fields."""
    url = _first(r, "url", "post_url", "input_url")
    text = _first(r, "content", "description", "caption", "post_text", "text", default="")
    author = _first(r, "user_username_raw", "page_name", "user_posted", "profile_username", "profile_name", "account", "author",
                    "user_name", default=platform)
    metrics = {
        "likes": _int(_first(r, "likes", "num_likes", "digg_count", "likes_count")),
        "comments": _int(_first(r, "num_comments", "comments_count", "comment_count", "num_comments_count")
                         if not isinstance(r.get("comments"), (int, str)) else r.get("comments")),
        "views": _int(_first(r, "video_view_count", "play_count", "views", "video_play_count", "view_count")),
        "shares": _int(_first(r, "num_shares", "share_count", "shares")),
        "saves": _int(_first(r, "collect_count", "saves", "num_saves")),
    }
    metrics = {k: v for k, v in metrics.items() if v is not None}
    comments = r.get("top_comments") or r.get("latest_comments") or (r.get("comments") if isinstance(r.get("comments"), list) else []) or []
    if isinstance(comments, list) and comments:
        metrics["top_comments"] = [
            {"author": _first(c, "user_commenting", "commenter_user_name", "user", default=""),
             "text": _first(c, "comment", "comment_text", "text", default="")}
            for c in comments[:20] if isinstance(c, dict)]
    media = _first(r, "thumbnail", "preview_image", "photos", "image", "display_url")
    if isinstance(media, list):
        media = media[0] if media else None
    title = (text or "").strip().split("\n")[0][:140] or f"{platform} post by {author}"
    return {
        "url": url, "title": title, "body": text, "outlet": author, "metrics": metrics,
        "published_at": _date(_first(r, "date_posted", "create_time", "datetime", "timestamp", "date")), "media_url": media,
    }


def bd_trigger(platform, inputs, expected, note=None):
    """Trigger one Bright Data 'discover posts by profile URL' snapshot. Reserves `expected` records first."""
    if not config.BRIGHTDATA_API_KEY:
        raise RuntimeError("BRIGHTDATA_API_KEY is not set")
    spend.guard("brightdata", expected)
    r = httpx.post(f"{BD}/trigger", headers=_bd_headers(), timeout=30,
                   params={"dataset_id": DATASETS[platform](), "include_errors": "true", "type": "discover_new",
                           "discover_by": DISCOVER_BY[platform]},
                   json={"input": inputs})
    if r.status_code >= 400:
        raise RuntimeError(f"Bright Data {r.status_code}: {r.text[:300]}")
    sid = r.json()["snapshot_id"]
    x("INSERT INTO social_snapshots (snapshot_id, platform, expected_records) VALUES (%s,%s,%s)",
      (sid, platform, expected))
    return sid


def trigger_snapshots():
    """Trigger one Bright Data snapshot per platform for the tracked (confirmed) accounts."""
    if not config.BRIGHTDATA_API_KEY:
        return {"skipped": "BRIGHTDATA_API_KEY not set"}
    out = {}
    start_date = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%m-%d-%Y")
    for platform, ds in DATASETS.items():
        if q("SELECT 1 FROM social_snapshots WHERE platform=%s AND status='running'", (platform,)):
            out[platform] = "already running"
            continue
        handles = q("""SELECT DISTINCT term_or_handle FROM collection_terms
                       WHERE platform=%s AND type='account' AND confirmed""", (platform,))
        if not handles:
            out[platform] = "no confirmed accounts"
            continue
        inputs = [{"url": h["term_or_handle"], "num_of_posts": config.BD_POSTS_PER_PROFILE, "start_date": start_date}
                  for h in handles]
        expected = len(inputs) * config.BD_POSTS_PER_PROFILE
        try:
            sid = bd_trigger(platform, inputs, expected)
            out[platform] = f"triggered {sid}"
        except spend.SpendCapExceeded as e:
            out[platform] = str(e)
        except Exception as e:
            health(f"Bright Data {platform}", False, error=str(e))
            out[platform] = f"error: {e}"[:200]
    return out


def collect_snapshots(deduper=None):
    """Poll running snapshots; download and store finished ones. Returns new item ids."""
    if not config.BRIGHTDATA_API_KEY:
        return [], {"skipped": "BRIGHTDATA_API_KEY not set"}
    deduper = deduper or Deduper()
    new_ids, out = [], {}
    for snap in q("SELECT * FROM social_snapshots WHERE status='running'"):
        sid, platform = snap["snapshot_id"], snap["platform"]
        try:
            p = httpx.get(f"{BD}/progress/{sid}", headers=_bd_headers(), timeout=20)
            p.raise_for_status()
            status = p.json().get("status")
            if status in ("running", "starting", "building"):
                out[platform] = "still running"
                continue
            if status == "failed":
                x("UPDATE social_snapshots SET status='failed', finished_at=now() WHERE snapshot_id=%s", (sid,))
                health(f"Bright Data {platform}", False, error="snapshot failed")
                continue
            d = httpx.get(f"{BD}/snapshot/{sid}", headers=_bd_headers(), params={"format": "json"}, timeout=60)
            d.raise_for_status()
            records = d.json()
            if isinstance(records, dict):
                records = records.get("data") or []
            spend.record("brightdata", len(records), 0, f"{platform} snapshot {sid}")
            flat = []
            for rec in records:
                if isinstance(rec, dict) and isinstance(rec.get("posts"), list) and not rec.get("description"):
                    for p_ in rec["posts"]:
                        if isinstance(p_, dict):
                            flat.append({**p_, "user_posted": rec.get("account") or rec.get("profile_name")})
                else:
                    flat.append(rec)
            records = flat
            count = 0
            for rec in records:
                if not isinstance(rec, dict) or rec.get("error"):
                    continue
                n = normalise_record(platform, rec)
                if not n["url"]:
                    continue
                iid = insert_item(source_type="social", platform=platform, url=n["url"], title=n["title"],
                                  body=n["body"], outlet=n["outlet"], language=guess_language(n["body"]),
                                  published_at=n["published_at"], metrics=n["metrics"], media_url=n["media_url"],
                                  malaysian=True, deduper=deduper)
                if iid:
                    new_ids.append(iid)
                    count += 1
                else:
                    update_metrics(n["url"], n["metrics"])  # refresh metrics on re-collection
            x("UPDATE social_snapshots SET status='done', finished_at=now() WHERE snapshot_id=%s", (sid,))
            health(f"Bright Data {platform}", True, count)
            out[platform] = f"{count} new of {len(records)}"
        except Exception as e:
            health(f"Bright Data {platform}", False, error=str(e))
            out[platform] = f"error: {e}"[:200]
    return new_ids, out


# ---------------------------------------------------------------- YouTube


def _yt(endpoint, cost, **params):
    spend.guard("youtube", cost)
    r = httpx.get(f"{YT}/{endpoint}", params={**params, "key": config.YOUTUBE_API_KEY}, timeout=20)
    spend.record("youtube", cost, 0, endpoint)
    r.raise_for_status()
    return r.json()


def collect_youtube(days=7, searches_per_run=2, time_budget=None):
    if not config.YOUTUBE_API_KEY:
        return [], {"skipped": "YOUTUBE_API_KEY not set"}
    time_budget = time_budget or config.JOB_TIME_BUDGET
    start = time.time()
    since = datetime.now(timezone.utc) - timedelta(days=days)
    deduper = Deduper()
    video_ids = []
    stats = {}
    try:
        for row in q("""SELECT DISTINCT term_or_handle FROM collection_terms
                        WHERE platform='youtube' AND type='account' AND confirmed"""):
            h = row["term_or_handle"]
            params = {"part": "contentDetails"}
            if h.startswith("UC"):
                params["id"] = h
            else:
                params["forHandle"] = h if h.startswith("@") else "@" + h
            ch = _yt("channels", 1, **params).get("items", [])
            if not ch:
                continue
            uploads = ch[0]["contentDetails"]["relatedPlaylists"]["uploads"]
            pl = _yt("playlistItems", 1, part="contentDetails", playlistId=uploads, maxResults=25)
            for it in pl.get("items", []):
                pub = _date(it["contentDetails"].get("videoPublishedAt"))
                if pub and pub >= since:
                    video_ids.append(it["contentDetails"]["videoId"])
        kws = q("""SELECT DISTINCT term_or_handle FROM collection_terms
                   WHERE platform='youtube' AND type IN ('keyword','hashtag') ORDER BY 1""")
        for row in kws[:searches_per_run]:
            res = _yt("search", 100, part="id", q=row["term_or_handle"], type="video", regionCode="MY",
                      publishedAfter=since.strftime("%Y-%m-%dT%H:%M:%SZ"), maxResults=25, order="date")
            video_ids += [i["id"]["videoId"] for i in res.get("items", []) if i["id"].get("videoId")]
    except spend.SpendCapExceeded as e:
        stats["stopped"] = str(e)
    except Exception as e:
        health("YouTube", False, error=str(e))
        return [], {"error": str(e)[:200]}

    new_ids = []
    video_ids = list(dict.fromkeys(video_ids))
    for i in range(0, len(video_ids), 50):
        if time.time() - start > time_budget:
            break
        try:
            vids = _yt("videos", 1, part="snippet,statistics", id=",".join(video_ids[i:i + 50]))
        except Exception as e:
            stats["error"] = str(e)[:200]
            break
        for v in vids.get("items", []):
            sn, st = v["snippet"], v.get("statistics", {})
            url = f"https://www.youtube.com/watch?v={v['id']}"
            metrics = {k: _int(st.get(src)) for k, src in
                       (("views", "viewCount"), ("likes", "likeCount"), ("comments", "commentCount"))
                       if st.get(src) is not None}
            if metrics.get("comments"):
                try:
                    ct = _yt("commentThreads", 1, part="snippet", videoId=v["id"], maxResults=20, order="relevance")
                    metrics["top_comments"] = [
                        {"author": c["snippet"]["topLevelComment"]["snippet"].get("authorDisplayName", ""),
                         "text": c["snippet"]["topLevelComment"]["snippet"].get("textOriginal", "")}
                        for c in ct.get("items", [])]
                except Exception:
                    pass
            body = f"{sn.get('title', '')}\n{sn.get('description', '')}"
            iid = insert_item(source_type="social", platform="youtube", url=url, title=sn.get("title"),
                              body=sn.get("description"), outlet=sn.get("channelTitle"), language=guess_language(body),
                              published_at=_date(sn.get("publishedAt")), metrics=metrics,
                              media_url=(sn.get("thumbnails", {}).get("medium") or {}).get("url"),
                              malaysian=True, deduper=deduper)
            if iid:
                new_ids.append(iid)
            else:
                update_metrics(url, metrics)
    health("YouTube", True, len(new_ids))
    stats["new_items"] = len(new_ids)
    return new_ids, stats
