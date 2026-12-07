"""Targeted test runs: collect a specific topic from chosen publications (websites + social profiles) over
chosen date windows. Used for one-off checks such as "did Carlist and Piston cover story X?"."""
from __future__ import annotations

import html as html_lib
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote_plus, urljoin, urlparse

import feedparser
import httpx

from . import matching
from .ingest import news, social, unlocker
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


def _get(url, log=None, via_unlocker_on_fail=True):
    """Fetch a URL directly; if the site blocks us (403, timeout...) retry through Bright Data Web Unlocker.
    Returns (text, how)."""
    try:
        r = httpx.get(url, headers={"User-Agent": UA}, timeout=20, follow_redirects=True)
        r.raise_for_status()
        return r.text, "direct"
    except Exception as e:
        if not (via_unlocker_on_fail and unlocker.enabled()):
            raise
        if log is not None:
            log.append(f"  direct fetch failed ({str(e)[:60]}); retrying via Bright Data Web Unlocker")
        return unlocker.fetch(url), "unlocker"


def _feed_entries(url):
    r = httpx.get(url, headers={"User-Agent": UA}, timeout=25, follow_redirects=True)
    r.raise_for_status()
    return feedparser.parse(r.content).entries


_SKIP_PATH = re.compile(r"/(tag|tags|category|categories|author|page|search|login|register|wp-|feed|cdn-cgi)(/|$)|[?#]")


def _html_results(html, base_url, dom):
    """Article links from a site's HTML search-results page: same-domain links with an article-like slug."""
    out = {}
    for href, inner in re.findall(r'<a\s[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', html, flags=re.S | re.I):
        link = urljoin(base_url, href.strip())
        if dom not in domain_of(link) or _SKIP_PATH.search(urlparse(link).path + ("?" if urlparse(link).query else "")):
            continue
        slug = urlparse(link).path.rstrip("/").rsplit("/", 1)[-1]
        if slug.count("-") < 3:
            continue
        title = html_lib.unescape(re.sub(r"<[^>]+>", " ", inner))
        title = re.sub(r"\s+", " ", title).strip()
        if len(title) < 15 and link in out:
            continue
        if len(title) >= len(out.get(link, {}).get("title", "")):
            out[link] = {"link": link, "title": title or slug.replace("-", " "), "summary": ""}
    return list(out.values())


def _site_search(spec, dom, qtext, log):
    """spec is a bare domain (WordPress search feed assumed) or a URL template containing {q}."""
    url = spec.replace("{q}", quote_plus(qtext)) if "{q}" in spec else f"https://{dom}/?s={quote_plus(qtext)}&feed=rss2"
    text, how = _get(url, log)
    head = text.lstrip()[:200].lower()
    if head.startswith("<?xml") or "<rss" in head or "<feed" in head:
        entries = feedparser.parse(text.encode()).entries
    else:
        entries = _html_results(text, url, dom)
    return entries, how


def _full_text(link, log, budget):
    """Article text: direct first, then Web Unlocker (limited by `budget`, a one-item list counter)."""
    try:
        import trafilatura
        try:
            r = httpx.get(link, headers={"User-Agent": UA}, timeout=15, follow_redirects=True)
            r.raise_for_status()
            html = r.text
        except Exception:
            if not unlocker.enabled() or budget[0] <= 0:
                return None
            budget[0] -= 1
            html = unlocker.fetch(link)
        return trafilatura.extract(html, include_comments=False, include_tables=False)
    except Exception as e:
        log.append(f"  full text failed for {link[:80]} ({str(e)[:60]})")
        return None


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


def web_search(domains, queries, windows, deduper, log, article_budget=15):
    """Per site: Google News RSS `site:` search, plus the site's own search (WordPress feed or HTML results page).
    Sites that block cloud servers are fetched through Bright Data Web Unlocker when it is configured.
    A domain line can be a bare domain or a search URL template with {q}, e.g. https://www.carlist.my/news?q={q}"""
    new_ids = []
    if not unlocker.enabled():
        log.append("Web Unlocker not configured: sites that block cloud servers can only be read via Google News.")
    for spec in domains:
        dom = domain_of(spec) if "://" in spec else spec.strip().lower().removeprefix("www.")
        candidates = {}
        for qtext in queries:
            gn = (f"https://news.google.com/rss/search?q={quote_plus(qtext + ' site:' + dom)}"
                  f"&hl=en-MY&gl=MY&ceid=MY:en")
            name = f"Targeted Google News: {dom}"
            try:
                entries = _feed_entries(gn)
                health(name, True, len(entries))
                log.append(f"{name} '{qtext}': {len(entries)} results")
                from .articles import decode_google_news
                for e in entries[:25]:
                    real = decode_google_news(e.get("link") or "")
                    if real:  # never store news.google.com redirect links
                        e["link"] = real
                        candidates.setdefault(real, (e, "Google News"))
            except Exception as e:
                health(name, False, error=str(e))
                log.append(f"{name} '{qtext}': failed ({str(e)[:80]})")
            name = f"Targeted site search: {dom}"
            try:
                entries, how = _site_search(spec, dom, qtext, log)
                health(name, True, len(entries))
                log.append(f"{name} '{qtext}': {len(entries)} results ({how})")
                for e in entries:
                    link = e.get("link")
                    if link and dom in domain_of(link):
                        candidates.setdefault(link, (e, "site"))
            except Exception as e:
                health(name, False, error=str(e))
                log.append(f"{name} '{qtext}': failed ({str(e)[:300]})")
        budget = [article_budget]
        for link, (e, label) in candidates.items():
            pub = _entry_date(e)  # date windows only limit paid social collection; web results are free
            title = re.sub(r"<[^>]+>", "", e.get("title") or "").strip()
            if label == "Google News" and " - " in title:
                title = title.rsplit(" - ", 1)[0]
            summary = re.sub(r"<[^>]+>", " ", e.get("summary") or "").strip()
            body = summary
            if label != "Google News":
                full = _full_text(link, log, budget)
                if full and len(full) > 200:
                    body = full[:20000]
            iid = insert_item(source_type="news", platform="web", url=link, title=title, body=body,
                              outlet=dom, language=guess_language(f"{title} {body}"), published_at=pub,
                              malaysian=True, deduper=deduper)
            if iid:
                new_ids.append(iid)
        used = article_budget - budget[0]
        if used:
            log.append(f"{dom}: {used} article pages read via Web Unlocker")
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
