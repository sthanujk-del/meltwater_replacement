"""Social coverage from media-list accounts via Apify (spec 6), plus YouTube Data API for media-list channels.

Flow: start_run() starts an actor asynchronously with a webhook → /api/webhooks/apify queues `ingest_social_run`
→ ingest_run() downloads the dataset, normalises to items, tags outlets, runs Boolean matching.
Fallback: the `apify_poll` job checks runs older than 3 minutes. Every step is idempotent (url_hash unique).
"""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import time
from datetime import date, datetime, timedelta, timezone

import httpx
from psycopg.types.json import Jsonb

from . import config, spend
from . import medialist as ml
from .db import q, q1, x
from .ingest.common import guess_language, url_hash

log = logging.getLogger(__name__)
API = "https://api.apify.com/v2"
BASE_URL = os.environ.get("PUBLIC_BASE_URL", "https://voxmonitoring.vercel.app")
TOKEN = os.environ.get("APIFY_TOKEN")

# (platform, purpose, actor, USD per result, rank, active, note). Editable in the table; this only seeds it.
SOURCES = [
    ("instagram", "posts", "apify/instagram-scraper", 0.0027, 1, True, "user posts + reels, onlyPostsNewerThan"),
    ("instagram", "posts", "apify/instagram-post-scraper", 0.0027, 2, True, "fallback"),
    ("tiktok", "posts", "clockworks/tiktok-scraper", 0.005, 1, True, "profile videos, oldestPostDateUnified"),
    ("tiktok", "posts", "clockworks/free-tiktok-scraper", 0.005, 2, True, "fallback (same input)"),
    ("facebook", "posts", "apify/facebook-posts-scraper", 0.006, 1, True, "page URL, newer/older than"),
    ("tiktok", "keyword", "clockworks/tiktok-scraper", 0.005, 1, True, "searchQueries"),
    ("instagram", "keyword", "apify/instagram-scraper", 0.0027, 1, True, "hashtag explore URLs"),
    ("facebook", "keyword", "datafinch/facebook-keyword-search-scraper", 0.01, 1, False, "candidate; untested"),
    ("instagram", "stories", "instagram-scrapers/instagram-stories-scraper-downloader", 0.01, 1, True, "spec 6.3 #1"),
    ("instagram", "stories", "datavoyantlab/instagram-story-downloader", 0.01, 2, True, "spec 6.3 #2"),
    ("instagram", "stories", "lance_api/instagram-stories-scraper-api", 0.01, 3, True, "spec 6.3 #3"),
]

# The six outlets Thanuj verified (spec 9); in TEST_MODE the recurring collector is limited to these.
CORE_OUTLETS = ["Carlist.my", "Hans Cheong (Carlist editor)", "Paul Tan's Automotive News", "Careta.my",
                "Hezeri Samsuri", "SoyaCincau"]


def configured():
    return bool(os.environ.get("APIFY_TOKEN") or TOKEN)


def _token():
    return os.environ.get("APIFY_TOKEN") or TOKEN


def seed_sources():
    for p, purpose, actor, price, rank, active, note in SOURCES:
        x("""INSERT INTO social_sources (platform, purpose, actor, price_per_result, rank, active, note)
             VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (platform, purpose, actor) DO NOTHING""",
          (p, purpose, actor, price, rank, active, note))
    return q1("SELECT count(*) AS n FROM social_sources")["n"]


def actors(platform, purpose):
    return q("""SELECT * FROM social_sources WHERE platform=%s AND purpose=%s AND active ORDER BY rank""",
             (platform, purpose))


# ------------------------------------------------------------------ inputs per actor

def build_input(actor, platform, purpose, handles, date_from: date, date_to: date | None, limit: int, queries=()):
    df = date_from.isoformat()
    dt = (date_to or date.today()).isoformat()
    if actor == "apify/instagram-scraper":
        if purpose == "keyword":
            urls = [f"https://www.instagram.com/explore/tags/{re.sub(r'[^\w]', '', t).lower()}/" for t in queries]
        else:
            urls = [ml.handle_url("instagram", h) for h in handles]
        return {"directUrls": urls, "resultsType": "posts", "resultsLimit": limit, "onlyPostsNewerThan": df,
                "addParentData": False}
    if actor == "apify/instagram-post-scraper":
        return {"username": list(handles), "resultsLimit": limit, "onlyPostsNewerThan": df}
    if actor in ("clockworks/tiktok-scraper", "clockworks/free-tiktok-scraper"):
        base = {"resultsPerPage": limit, "shouldDownloadVideos": False, "shouldDownloadCovers": False,
                "downloadSubtitlesOptions": "NEVER_DOWNLOAD_SUBTITLES", "shouldDownloadSlideshowImages": False,
                "excludePinnedPosts": True, "commentsPerPost": 0}
        if purpose == "keyword":
            return {**base, "searchQueries": list(queries), "searchSection": "/video"}
        return {**base, "profiles": [h.lstrip("@") for h in handles], "profileScrapeSections": ["videos"],
                "profileSorting": "latest", "oldestPostDateUnified": df, "newestPostDate": dt}
    if actor == "apify/facebook-posts-scraper":
        return {"startUrls": [{"url": ml.handle_url("facebook", h)} for h in handles], "resultsLimit": limit,
                "onlyPostsNewerThan": df, "onlyPostsOlderThan": dt}
    if actor == "datafinch/facebook-keyword-search-scraper":
        return {"keywords": list(queries), "maxResults": limit}
    if purpose == "stories":
        return {"usernames": list(handles), "username": list(handles), "profiles": list(handles)}
    raise ValueError(f"no input template for {actor}")


# ------------------------------------------------------------------ start / poll / ingest

def start_run(platform, purpose, handles=(), date_from=None, date_to=None, limit=30, tag=None, queries=(),
              actor=None, attempt_rank=1):
    """Start one Apify actor run (async, with webhook). Returns run info or {'skipped': reason}."""
    if not configured():
        return {"skipped": "APIFY_TOKEN not set"}
    cands = actors(platform, purpose)
    if actor:
        cands = [c for c in cands if c["actor"] == actor] or cands
    cands = [c for c in cands if c["rank"] >= attempt_rank]
    if not cands:
        return {"skipped": f"no active actor for {platform}/{purpose}"}
    src = cands[0]
    date_from = date_from or (date.today() - timedelta(days=3))
    n_inputs = max(1, len(handles) or len(queries))
    est = float(src["price_per_result"]) * limit * n_inputs
    spend.guard("apify", est)
    inp = build_input(src["actor"], platform, purpose, list(handles), date_from, date_to, limit, list(queries))
    hook = [{"eventTypes": ["ACTOR.RUN.SUCCEEDED", "ACTOR.RUN.FAILED", "ACTOR.RUN.TIMED_OUT", "ACTOR.RUN.ABORTED"],
             "requestUrl": f"{BASE_URL}/api/webhooks/apify?secret={config.CRON_SECRET or ''}"}]
    params = {"token": _token(), "webhooks": base64.b64encode(json.dumps(hook).encode()).decode(),
              "maxItems": limit * n_inputs, "maxTotalChargeUsd": round(max(est * 1.5, 0.05), 2)}
    r = httpx.post(f"{API}/acts/{src['actor'].replace('/', '~')}/runs", params=params, json=inp, timeout=30)
    if r.status_code >= 400:
        raise RuntimeError(f"Apify start {src['actor']} → {r.status_code}: {r.text[:200]}")
    run = r.json()["data"]
    spend.record("apify", 0, est, f"reserve {run['id']} {src['actor']}")
    payload = {"handles": list(handles), "queries": list(queries), "from": date_from.isoformat(),
               "to": (date_to.isoformat() if date_to else None), "limit": limit, "rank": src["rank"]}
    x("""INSERT INTO apify_runs (run_id, actor, platform, purpose, tag, payload, status, dataset_id, est_usd)
         VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (run_id) DO NOTHING""",
      (run["id"], src["actor"], platform, purpose, tag, Jsonb(payload), run.get("status", "RUNNING"),
       run.get("defaultDatasetId"), est))
    return {"run_id": run["id"], "actor": src["actor"], "est_usd": round(est, 3)}


def poll_runs():
    """Fallback when a webhook was missed: check runs older than 3 minutes; queue ingestion of finished ones."""
    from .queue import enqueue
    if not configured():
        return {"skipped": "APIFY_TOKEN not set"}
    out = {"checked": 0, "queued": 0}
    for r in q("""SELECT run_id FROM apify_runs WHERE NOT ingested AND started_at < now() - interval '3 minutes'
                  ORDER BY started_at LIMIT 20"""):
        out["checked"] += 1
        try:
            st = httpx.get(f"{API}/actor-runs/{r['run_id']}", params={"token": _token()}, timeout=15).json()["data"]
        except Exception as e:
            out.setdefault("errors", []).append(str(e)[:100])
            continue
        x("UPDATE apify_runs SET status=%s WHERE run_id=%s", (st["status"], r["run_id"]))
        if st["status"] not in ("READY", "RUNNING"):
            enqueue("ingest_social_run", {"run_id": r["run_id"]}, dedupe_key=f"ingest:{r['run_id']}", priority=2)
            out["queued"] += 1
    return out


def ingest_run(run_id):
    run = q1("SELECT * FROM apify_runs WHERE run_id=%s", (run_id,))
    if not run:
        return {"skipped": "unknown run"}
    if run["ingested"]:
        return {"skipped": "already ingested"}
    st = httpx.get(f"{API}/actor-runs/{run_id}", params={"token": _token()}, timeout=20).json()["data"]
    status = st["status"]
    if status in ("READY", "RUNNING"):
        raise RuntimeError("run still in progress")  # retried with backoff
    cost = float(st.get("usageTotalUsd") or 0)
    # replace the reservation with the real cost
    spend.record("apify", 0, cost - float(run["est_usd"] or 0), f"settle {run_id}")
    records = []
    if st.get("defaultDatasetId"):
        r = httpx.get(f"{API}/datasets/{st['defaultDatasetId']}/items",
                      params={"token": _token(), "clean": "true", "format": "json", "limit": 2000}, timeout=40)
        records = r.json() if r.status_code == 200 else []
    p = run["payload"] or {}
    new_ids = []
    for rec in records:
        if not isinstance(rec, dict) or rec.get("error"):
            continue
        norm = normalise(run["platform"], rec)
        if not norm or not norm.get("url"):
            continue
        df, dt = p.get("from"), p.get("to")
        pub = norm.get("published_at")
        if pub and df and pub.date() < date.fromisoformat(df) - timedelta(days=1):
            continue
        if pub and dt and pub.date() > date.fromisoformat(dt) + timedelta(days=1):
            continue
        iid = store(run["platform"], norm, via=f"apify:{run['actor']}",
                    source_type="story" if run["purpose"] == "stories" else "social")
        if iid:
            new_ids.append(iid)
            if run["purpose"] == "stories":
                try:
                    from .stories import save_file
                    save_file(iid, norm.get("media"))
                except Exception as e:  # keep the item; the file can be retried from the drawer later
                    log.warning("story file save failed: %s", e)
    x("""UPDATE apify_runs SET status=%s, cost_usd=%s, items_found=%s, items_new=%s, ingested=TRUE,
         finished_at=now(), error=%s WHERE run_id=%s""",
      (status, cost, len(records), len(new_ids), None if status == "SUCCEEDED" else status, run_id))
    out = {"status": status, "records": len(records), "new": len(new_ids), "cost_usd": round(cost, 4)}
    # actor failed with nothing → try the next-ranked actor once (spec 6.1)
    if status != "SUCCEEDED" and not records and not p.get("fallback_tried"):
        nxt = [a for a in actors(run["platform"], run["purpose"]) if a["rank"] > (p.get("rank") or 1)]
        if nxt:
            try:
                out["fallback"] = start_run(run["platform"], run["purpose"], p.get("handles") or (),
                                            date.fromisoformat(p["from"]),
                                            date.fromisoformat(p["to"]) if p.get("to") else None,
                                            p.get("limit", 30), run["tag"], p.get("queries") or (),
                                            attempt_rank=nxt[0]["rank"])
            except Exception as e:
                out["fallback_error"] = str(e)[:200]
    if new_ids:
        from . import matching
        out["new_matches"] = matching.match_items(new_ids)
    from .ingest.common import health
    health(f"Apify {run['platform']}", status == "SUCCEEDED", len(new_ids), None if status == "SUCCEEDED" else status)
    return out


# ------------------------------------------------------------------ normalise + store

def _g(d, path, default=None):
    cur = d
    for k in path.split("."):
        if not isinstance(cur, dict):
            return default
        cur = cur.get(k)
    return default if cur in (None, "", []) else cur


def _int(v):
    try:
        return int(float(v)) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _dt(v):
    if v in (None, ""):
        return None
    if isinstance(v, (int, float)) or (isinstance(v, str) and v.isdigit()):
        ts = float(v)
        return datetime.fromtimestamp(ts / 1000 if ts > 1e11 else ts, tz=timezone.utc)
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def normalise(platform, r):
    if platform == "instagram":
        url = r.get("url") or (f"https://www.instagram.com/p/{r['shortCode']}/" if r.get("shortCode") else None)
        text = r.get("caption") or ""
        author = r.get("ownerUsername") or _g(r, "owner.username")
        coauthors = [c.get("username") for c in (r.get("coauthorProducers") or []) if isinstance(c, dict)]
        m = {"likes": _int(r.get("likesCount")), "comments": _int(r.get("commentsCount")),
             "views": _int(r.get("videoPlayCount") or r.get("videoViewCount")), "type": r.get("type")}
        comments = [{"author": c.get("ownerUsername", ""), "text": c.get("text", "")}
                    for c in (r.get("latestComments") or [])[:20] if isinstance(c, dict)]
        media = r.get("displayUrl") or (r.get("images") or [None])[0]
        pub = _dt(r.get("timestamp"))
        if r.get("mediaUrl") or r.get("storyId") or r.get("expiringAt"):  # stories actors
            sid = r.get("storyId") or r.get("id") or r.get("pk")
            url = url or r.get("storyUrl") or (f"https://www.instagram.com/stories/{author or r.get('username')}/{sid}/"
                                               if sid else r.get("mediaUrl"))
            media = r.get("mediaUrl") or r.get("videoUrl") or r.get("imageUrl") or media
            author = author or r.get("username")
            pub = pub or _dt(r.get("takenAt") or r.get("taken_at"))
    elif platform == "tiktok":
        url = r.get("webVideoUrl") or r.get("url")
        text = r.get("text") or ""
        author = _g(r, "authorMeta.name") or _g(r, "authorMeta.uniqueId") or r.get("author")
        coauthors = []
        m = {"likes": _int(r.get("diggCount")), "comments": _int(r.get("commentCount")),
             "views": _int(r.get("playCount")), "shares": _int(r.get("shareCount")),
             "saves": _int(r.get("collectCount"))}
        comments = []
        media = _g(r, "videoMeta.coverUrl") or _g(r, "covers.default")
        pub = _dt(r.get("createTimeISO") or r.get("createTime"))
    elif platform == "facebook":
        url = r.get("url") or r.get("topLevelUrl") or r.get("facebookUrl")
        text = r.get("text") or r.get("message") or ""
        author = r.get("pageName") or _g(r, "user.name") or r.get("facebookUrl")
        coauthors = []
        m = {"likes": _int(r.get("likes") or r.get("reactionsCount")), "comments": _int(r.get("comments")),
             "shares": _int(r.get("shares")), "views": _int(r.get("viewsCount") or r.get("videoViewCount"))}
        comments = []
        media = r.get("thumbnail") or next((_g(x_, "thumbnail") or _g(x_, "photo_image.uri") for x_ in (r.get("media") or [])
                      if isinstance(x_, dict)), None)
        pub = _dt(r.get("time") or r.get("timestamp"))
    else:
        return None
    m = {k: v for k, v in m.items() if v is not None}
    if comments:
        m["top_comments"] = comments
    if coauthors:
        m["coauthors"] = coauthors
    title = (text or "").strip().split("\n")[0][:140] or f"{platform} post by {author}"
    return {"url": url, "text": text, "title": title, "author": author, "metrics": m, "media": media,
            "published_at": pub, "raw_handle": author}


def _facebook_handle_from(author_or_url):
    if author_or_url and "facebook.com" in str(author_or_url):
        return ml.handle_from_url("facebook", author_or_url)
    return author_or_url


def store(platform, n, via, source_type="social"):
    """Insert a normalised post once (url_hash unique). Returns the new item id, or None if already stored."""
    from .ingest.common import normalise_url
    url = normalise_url(n["url"]) if source_type != "story" else n["url"]
    h = url_hash(url)
    if q1("SELECT 1 FROM rejected_fingerprints WHERE url_hash=%s LIMIT 1", (h,)):
        return None
    handle = n.get("raw_handle")
    oid = ml.outlet_for_handle(platform, handle) or ml.outlet_for_handle(platform, _facebook_handle_from(handle))
    if not oid and platform == "facebook":
        # page names ("Paul Tan's Automotive News") → outlet by name
        o = q1("SELECT id FROM media_outlets WHERE lower(name)=lower(%s)", (handle or "",))
        oid = o and o["id"]
    for co in n["metrics"].get("coauthors") or []:
        oid = oid or ml.outlet_for_handle(platform, co)
    owner = ml.owner_for_handle(platform, handle)
    outlet_name = handle
    if oid:
        o = q1("SELECT name FROM media_outlets WHERE id=%s", (oid,))
        outlet_name = o["name"] if o else handle
    body = n["text"] or ""
    row = q1("""INSERT INTO items (source_type, platform, url, url_hash, outlet_or_author, title, body, language,
                   published_at, metrics, media_url, is_malaysian_source, outlet_id, owned_by, extraction_method,
                   word_count, author, discovered_via, is_discovered)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'social',%s,%s,%s,%s)
                ON CONFLICT (url_hash) DO NOTHING RETURNING id""",
             (source_type, platform, url, h, outlet_name, n["title"][:1000], body[:20000],
              guess_language(f"{n['title']} {body[:800]}"), n.get("published_at") or datetime.now(timezone.utc),
              Jsonb(n["metrics"]), n.get("media"), True, oid, owner, len(re.findall(r"\w+", body)), handle, via,
              oid is None))
    if row:
        return row["id"]
    # already stored (e.g. a joint Carlist × Hans Cheong post): refresh metrics only
    x("UPDATE items SET metrics = metrics || %s WHERE url_hash=%s", (Jsonb(n["metrics"]), h))
    return None


# ------------------------------------------------------------------ what to collect

def handles_for(platform, outlet_names=None, verified_only=True):
    sql = """SELECT h.handle, o.name FROM outlet_handles h JOIN media_outlets o ON o.id=h.outlet_id
             WHERE h.platform=%s AND o.active""" + (" AND h.verified" if verified_only else "")
    args = [platform]
    if outlet_names:
        sql += " AND o.name = ANY(%s)"
        args.append(list(outlet_names))
    return [r["handle"] for r in q(sql + " ORDER BY o.tier, o.name", args)]


def collect_window(date_from: date, date_to: date | None, outlet_names=None, platforms=("instagram", "tiktok", "facebook"),
                   limit=60, tag=None, batch=6):
    """Start account-based runs for every verified handle (optionally limited to outlets) in a date window."""
    out = {}
    for p in platforms:
        hs = handles_for(p, outlet_names)
        for i in range(0, len(hs), batch):
            try:
                out[f"{p}:{i}"] = start_run(p, "posts", hs[i:i + batch], date_from, date_to, limit, tag)
            except spend.SpendCapExceeded as e:
                out[f"{p}:{i}"] = {"stopped": str(e)}
                return out
            except Exception as e:
                out[f"{p}:{i}"] = {"error": str(e)[:200]}
    return out


# ------------------------------------------------------------------ YouTube (existing Data API code path)

YT = "https://www.googleapis.com/youtube/v3"


def _yt(endpoint, cost, **params):
    spend.guard("youtube", cost)
    r = httpx.get(f"{YT}/{endpoint}", params={**params, "key": config.YOUTUBE_API_KEY}, timeout=20)
    spend.record("youtube", cost, 0, endpoint)
    r.raise_for_status()
    return r.json()


def youtube_window(date_from: date, date_to: date | None = None, outlet_names=None, budget_s=45, max_pages=6):
    """Uploads of media-list YouTube channels within a window, with stats. ~1 quota unit per call."""
    if not config.YOUTUBE_API_KEY:
        return {"skipped": "YOUTUBE_API_KEY not set"}
    t0 = time.time()
    since = datetime.combine(date_from, datetime.min.time(), tzinfo=timezone.utc) - timedelta(hours=8)
    until = (datetime.combine(date_to, datetime.max.time(), tzinfo=timezone.utc) if date_to else None)
    vids, out = [], {"channels": 0}
    for h in handles_for("youtube", outlet_names):
        if time.time() - t0 > budget_s:
            break
        params = {"part": "contentDetails"}
        if h.startswith("UC"):
            params["id"] = h
        else:
            params["forHandle"] = h if h.startswith("@") else "@" + h
        try:
            ch = _yt("channels", 1, **params).get("items", [])
        except Exception as e:
            out.setdefault("errors", []).append(f"{h}: {str(e)[:80]}")
            continue
        if not ch:
            continue
        out["channels"] += 1
        uploads = ch[0]["contentDetails"]["relatedPlaylists"]["uploads"]
        token = None
        for _ in range(max_pages):
            pl = _yt("playlistItems", 1, part="contentDetails", playlistId=uploads, maxResults=50,
                     **({"pageToken": token} if token else {}))
            older = False
            for it in pl.get("items", []):
                pub = _dt(it["contentDetails"].get("videoPublishedAt"))
                if not pub:
                    continue
                if pub < since:
                    older = True
                    continue
                if until and pub > until:
                    continue
                vids.append(it["contentDetails"]["videoId"])
            token = pl.get("nextPageToken")
            if older or not token:
                break
    new_ids = []
    vids = list(dict.fromkeys(vids))
    for i in range(0, len(vids), 50):
        data = _yt("videos", 1, part="snippet,statistics,contentDetails", id=",".join(vids[i:i + 50]))
        for v in data.get("items", []):
            sn, st = v["snippet"], v.get("statistics", {})
            m = {k: _int(st.get(src)) for k, src in (("views", "viewCount"), ("likes", "likeCount"),
                                                     ("comments", "commentCount")) if st.get(src) is not None}
            dur = v.get("contentDetails", {}).get("duration", "")
            m["format"] = "short" if re.fullmatch(r"PT(\d{1,2}S|1M|0M\d+S)", dur or "") else "video"
            n = {"url": f"https://www.youtube.com/watch?v={v['id']}", "text": sn.get("description") or "",
                 "title": sn.get("title") or "", "author": sn.get("channelTitle"), "metrics": m,
                 "media": (sn.get("thumbnails", {}).get("medium") or {}).get("url"),
                 "published_at": _dt(sn.get("publishedAt")), "raw_handle": None}
            # map channel → outlet via the handle list (channelTitle rarely equals the handle)
            n["raw_handle"] = _channel_handle(v["snippet"].get("channelId"), sn.get("channelTitle"))
            n["text"] = f"{n['title']}\n{n['text']}"
            iid = store("youtube", n, via="youtube_api")
            if iid:
                new_ids.append(iid)
    if new_ids:
        from . import matching
        out["new_matches"] = matching.match_items(new_ids)
    from .ingest.common import health
    health("YouTube (media list)", True, len(new_ids))
    out.update({"videos": len(vids), "new": len(new_ids)})
    return out


def _channel_handle(channel_id, title):
    r = q1("""SELECT h.handle FROM outlet_handles h JOIN media_outlets o ON o.id=h.outlet_id
              WHERE h.platform='youtube' AND (h.handle=%s OR lower(o.name)=lower(%s)
                 OR lower(replace(h.handle,'@',''))=lower(regexp_replace(%s,'[^A-Za-z0-9_]','','g'))) LIMIT 1""",
           (channel_id or "", title or "", title or ""))
    return r["handle"] if r else title


def add_to_media_list(item_id):
    """One-click 'add to media list' for a discovered account."""
    it = q1("SELECT id, platform, author, outlet_or_author FROM items WHERE id=%s", (item_id,))
    if not it or it["platform"] not in ("instagram", "tiktok", "facebook", "youtube"):
        return None
    handle = it["author"] or it["outlet_or_author"]
    oid, _ = ml.upsert_outlet(name=it["outlet_or_author"] or handle, type="creator", tier=3, source="discovered")
    ml.set_handle(oid, it["platform"], handle, verified=False)
    ml.lookup_cache_clear()
    x("UPDATE items SET outlet_id=%s, is_discovered=FALSE WHERE platform=%s AND lower(author)=lower(%s)",
      (oid, it["platform"], handle))
    return oid
