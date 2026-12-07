"""News collection: Google News RSS (en/ms/zh MY editions) for collection terms, plus direct Malaysian outlet feeds.
Collection is broad and free; Boolean precision happens locally."""
from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from urllib.parse import quote_plus

import feedparser
import httpx

from .. import config
from ..db import q
from .common import Deduper, domain_of, guess_language, health, insert_item, is_malaysian

log = logging.getLogger(__name__)

UA = "Mozilla/5.0 (compatible; VoxEurekaMonitor/0.1; media monitoring prototype)"

GOOGLE_EDITIONS = [  # (label, hl, gl, ceid)
    ("en-MY", "en-MY", "MY", "MY:en"),
    ("ms-MY", "ms", "MY", "MY:ms"),
    ("zh-MY", "zh-CN", "MY", "MY:zh-Hans"),
]

# Direct RSS feeds from Malaysian outlets. Failing feeds show up on the admin page (source health).
OUTLET_FEEDS = {
    "The Star": "https://www.thestar.com.my/rss/News/Nation",
    "The Star Business": "https://www.thestar.com.my/rss/Business/Business-News",
    "NST": "https://www.nst.com.my/feed",
    "Malay Mail": "https://www.malaymail.com/feed/rss/malaysia",
    "FMT": "https://www.freemalaysiatoday.com/feed/",
    "Bernama": "https://www.bernama.com/en/rssfeed.php",
    "Malaysiakini": "https://www.malaysiakini.com/rss/en/news.rss",
    "The Edge": "https://theedgemalaysia.com/rss",
    "Berita Harian": "https://www.bharian.com.my/feed",
    "Sinar Harian": "https://www.sinarharian.com.my/rssFeed/211",
    "Utusan": "https://www.utusan.com.my/feed/",
    "Sin Chew": "https://www.sinchew.com.my/feed/",
    "China Press": "https://www.chinapress.com.my/feed/",
    "Oriental Daily": "https://www.orientaldaily.com.my/feed",
    "paultan.org": "https://paultan.org/feed/",
    "Carlist": "https://www.carlist.my/news/feed",
    "WapCar": "https://www.wapcar.my/rss",
    "Piston.my": "https://piston.my/feed/",
}

PAYWALLED = {"theedgemalaysia.com", "thestar.com.my", "utusan.com.my", "malaysiakini.com"}


def _parse_date(entry):
    for key in ("published_parsed", "updated_parsed"):
        t = entry.get(key)
        if t:
            return datetime(*t[:6], tzinfo=timezone.utc)
    return datetime.now(timezone.utc)


def _strip_html(s):
    import re
    return re.sub(r"<[^>]+>", " ", s or "").replace("&nbsp;", " ").strip()


def _fetch(url):
    r = httpx.get(url, headers={"User-Agent": UA}, timeout=20, follow_redirects=True)
    r.raise_for_status()
    return feedparser.parse(r.content)


def collection_keywords():
    rows = q("SELECT DISTINCT term_or_handle FROM collection_terms WHERE platform='news' AND type='keyword'")
    return [r["term_or_handle"] for r in rows]


def _prefilter(text, terms_low):
    t = text.lower()
    return any(k in t for k in terms_low)


def extract_full_text(url):
    """trafilatura full text; returns None for paywalls / failures (we keep title + summary)."""
    if domain_of(url) in PAYWALLED:
        return None
    try:
        import trafilatura
        r = httpx.get(url, headers={"User-Agent": UA}, timeout=15, follow_redirects=True)
        if r.status_code != 200:
            return None
        return trafilatura.extract(r.text, include_comments=False, include_tables=False)
    except Exception:  # extraction is best-effort
        return None


def collect(days=7, time_budget=None, extract=True):
    time_budget = time_budget or config.JOB_TIME_BUDGET
    start = time.time()
    since = datetime.now(timezone.utc) - timedelta(days=days)
    terms = collection_keywords()
    terms_low = [t.strip('"').lower() for t in terms]
    deduper = Deduper()
    new_ids = []
    stats = {"feeds_ok": 0, "feeds_failed": 0, "new_items": 0, "duplicates": 0}

    jobs = []
    for term in terms:
        for label, hl, gl, ceid in GOOGLE_EDITIONS:
            url = (f"https://news.google.com/rss/search?q={quote_plus(term + f' when:{days}d')}"
                   f"&hl={hl}&gl={gl}&ceid={ceid}")
            jobs.append((f"Google News {label}: {term}", url, True))
    for name, url in OUTLET_FEEDS.items():
        jobs.append((f"RSS {name}", url, False))

    def fetch_one(job):
        name, url, is_google = job
        try:
            return job, _fetch(url), None
        except Exception as e:
            return job, None, str(e)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(fetch_one, jobs))

    to_extract = []
    for (name, url, is_google), feed, err in results:
        if err or feed is None:
            stats["feeds_failed"] += 1
            health(name, False, error=err)
            continue
        stats["feeds_ok"] += 1
        count = 0
        for e in feed.entries:
            pub = _parse_date(e)
            if pub < since:
                continue
            title = _strip_html(e.get("title"))
            summary = _strip_html(e.get("summary") or e.get("description"))
            link = e.get("link")
            if not link or not title:
                continue
            if is_google:
                src = e.get("source") or {}
                outlet = src.get("title") or (title.rsplit(" - ", 1)[-1] if " - " in title else "Google News")
                src_url = src.get("href") or link
                malaysian = is_malaysian(src_url)
                if " - " in title:
                    title = title.rsplit(" - ", 1)[0]
            else:
                if not _prefilter(f"{title} {summary}", terms_low):
                    continue
                outlet = name.replace("RSS ", "")
                malaysian = True
            iid = insert_item(source_type="news", platform="web", url=link, title=title, body=summary,
                              outlet=outlet, language=guess_language(f"{title} {summary}"), published_at=pub,
                              malaysian=malaysian, deduper=deduper)
            if iid:
                new_ids.append(iid)
                count += 1
                if not is_google:
                    to_extract.append((iid, link))
            else:
                stats["duplicates"] += 1
        health(name, True, count)
        if time.time() - start > time_budget:
            stats["stopped"] = "time budget"
            break

    if extract and to_extract:
        from ..db import x
        for iid, link in to_extract:
            if time.time() - start > time_budget:
                break
            text = extract_full_text(link)
            if text and len(text) > 200:
                x("UPDATE items SET body=%s, fetched_at=now() WHERE id=%s", (text[:20000], iid))

    stats["new_items"] = len(new_ids)
    return new_ids, stats
