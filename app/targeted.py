"""Targeted test runs: collect a specific topic from chosen publications (websites + social profiles) over
chosen date windows. Used for one-off checks such as "did Carlist and Piston cover story X?"."""
from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote_plus

import feedparser
import httpx

from . import matching
from .ingest import news, social
from .ingest.common import Deduper, domain_of, guess_language, health, insert_item

UA = news.UA


def _windows(text):
    """'2026-01-12..2026-01-22, 2026-08-05..2026-08-15' -> [(date, date), ...]"""
    out = []
    for part in (text or "").split(","):
        if ".." in part:
            a, b = [p.strip() for p in part.split("..", 1)]
            out.append((datetime.fromisoformat(a).date(), datetime.fromisoformat(b).date()))
    return out


def _in_windows(dt, windows):
    if not windows or not dt:
        return True
    d = dt.date()
    return any(a <= d <= b for a, b in windows)


def _feed_entries(url):
    r = httpx.get(url, headers={"User-Agent": UA}, timeout=25, follow_redirects=True)
    r.raise_for_status()
    return feedparser.parse(r.content).entries


def _entry_date(e):
    for k in ("published_parsed", "updated_parsed"):
        if e.get(k):
            return datetime(*e[k][:6], tzinfo=timezone.utc)
    for k in ("published", "updated"):
        if e.get(k):
            try:
                return parsedate_to_datetime(e[k])
            except (TypeError, ValueError):
                pass
    return None


def web_search(domains, queries, windows, deduper, log):
    """Per site: Google News RSS `site:` search, plus the site's own WordPress search feed if it has one.
    Full text via trafilatura where the site allows it."""
    new_ids = []
    for dom in domains:
        candidates = {}
        for qtext in queries:
            sources = [
                ("Google News", f"https://news.google.com/rss/search?q={quote_plus(qtext + ' site:' + dom)}"
                                f"&hl=en-MY&gl=MY&ceid=MY:en"),
                ("site search feed", f"https://{dom}/?s={quote_plus(qtext)}&feed=rss2"),
            ]
            for label, url in sources:
                name = f"Targeted {label}: {dom}"
                try:
                    entries = _feed_entries(url)
                    health(name, True, len(entries))
                    log.append(f"{name} '{qtext}': {len(entries)} results")
                except Exception as e:
                    health(name, False, error=str(e))
                    log.append(f"{name} '{qtext}': failed ({str(e)[:80]})")
                    continue
                for e in entries:
                    link = e.get("link")
                    if not link:
                        continue
                    if label == "site search feed" and dom not in domain_of(link):
                        continue
                    candidates.setdefault(link, (e, label))
        for link, (e, label) in candidates.items():
            pub = _entry_date(e)  # date windows only limit paid social collection; web results are free
            title = re.sub(r"<[^>]+>", "", e.get("title") or "").strip()
            if label == "Google News" and " - " in title:
                title = title.rsplit(" - ", 1)[0]
            summary = re.sub(r"<[^>]+>", " ", e.get("summary") or "").strip()
            body = summary
            if label != "Google News":
                full = news.extract_full_text(link)
                if full and len(full) > 200:
                    body = full[:20000]
            iid = insert_item(source_type="news", platform="web", url=link, title=title, body=body,
                              outlet=dom, language=guess_language(f"{title} {body}"), published_at=pub,
                              malaysian=True, deduper=deduper)
            if iid:
                new_ids.append(iid)
    return new_ids


def run(*, domains, queries, instagram, tiktok, facebook=(), windows_text="", posts_per_window=30):
    t0 = time.time()
    log = []
    windows = _windows(windows_text)
    deduper = Deduper()
    web_ids = web_search(domains, queries, windows, deduper, log)
    log.append("Website results are stored whatever their date; the topic search decides relevance.")
    log.append(f"Websites: {len(web_ids)} new items stored")
    snaps = {}
    for platform, profiles in (("instagram", instagram), ("tiktok", tiktok), ("facebook", facebook)):
        profiles = [p.strip() for p in profiles if p.strip()]
        if not profiles:
            continue
        inputs = []
        for p in profiles:
            if windows:
                for a, b in windows:
                    inputs.append({"url": p, "num_of_posts": posts_per_window,
                                   "start_date": a.strftime("%m-%d-%Y"), "end_date": b.strftime("%m-%d-%Y")})
            else:
                inputs.append({"url": p, "num_of_posts": posts_per_window})
        try:
            sid = social.bd_trigger(platform, inputs, len(inputs) * posts_per_window)
            snaps[platform] = sid
            log.append(f"Bright Data {platform}: snapshot {sid} triggered for {len(inputs)} profile/window inputs "
                       f"(max {len(inputs) * posts_per_window} records)")
        except Exception as e:
            log.append(f"Bright Data {platform}: {str(e)[:200]}")
    new_matches = matching.match_items(web_ids)
    log.append(f"New Boolean matches from websites: {new_matches}")
    return {"ok": True, "log": log, "snapshots": snaps, "seconds": round(time.time() - t0, 1)}
