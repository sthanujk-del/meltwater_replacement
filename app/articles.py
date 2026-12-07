"""Article pipeline (spec section 5): discovery → pending_urls → fetch & extract (direct, then Jina Reader) →
items with outlet/owned tags, word counts, extraction method → story clusters (SimHash) → Boolean matching.
Every function here is called from a short queue job (< 60 s) and is safe to retry."""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote_plus, urlparse

import feedparser
import httpx
from psycopg.types.json import Jsonb

from . import config, spend
from . import medialist as ml
from .db import q, q1, x
from .ingest.common import guess_language, health, normalise_url, title_key, url_hash

log = logging.getLogger(__name__)
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0 Safari/537.36")
HEADERS = {"User-Agent": UA, "Accept-Language": "en-MY,en;q=0.9,ms;q=0.8,zh;q=0.7",
           "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}
PAYWALLED = {"theedgemalaysia.com": "metered", "theedgemarkets.com": "metered", "malaysiakini.com": "hard",
             "thestar.com.my": "metered", "utusan.com.my": "metered"}
GOOGLE_EDITIONS = [("en-MY", "en-MY", "MY", "MY:en"), ("ms-MY", "ms", "MY", "MY:ms"), ("zh-MY", "zh-CN", "MY", "MY:zh-Hans")]
MIN_TEXT = 300


# ------------------------------------------------------------------ helpers

def canonical(url: str) -> str:
    return normalise_url(url)


def _dt(v):
    if not v:
        return None
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    if isinstance(v, time.struct_time):
        return datetime(*v[:6], tzinfo=timezone.utc)
    s = str(v).strip()
    for fn in (lambda s: datetime.fromisoformat(s.replace("Z", "+00:00")), parsedate_to_datetime):
        try:
            d = fn(s)
            return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError, IndexError):
            continue
    m = re.match(r"(\d{4})(\d{2})(\d{2})T?(\d{2})(\d{2})(\d{2})", s)  # GDELT seendate
    if m:
        return datetime(*map(int, m.groups()), tzinfo=timezone.utc)
    return None


def known(h):
    return bool(q1("""SELECT 1 FROM items WHERE url_hash=%s UNION ALL SELECT 1 FROM rejected_fingerprints WHERE url_hash=%s
                      UNION ALL SELECT 1 FROM pending_urls WHERE url_hash=%s LIMIT 1""", (h, h, h)))


def add_pending(url, source, *, title=None, snippet=None, published=None, outlet_id=None, tag=None):
    """Canonicalise, skip anything already stored, rejected or queued, and queue the rest for fetching."""
    if not url or "news.google.com" in url:
        return False
    url = canonical(url)
    h = url_hash(url)
    if known(h):
        if tag:  # scenario runs still want to know the URL was found
            x("UPDATE pending_urls SET tag=COALESCE(tag,%s) WHERE url_hash=%s", (tag, h))
        return False
    oid = outlet_id or ml.outlet_for_url(url)
    row = q1("""INSERT INTO pending_urls (url, url_hash, source, outlet_id, title_hint, snippet, published_hint, tag)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (url_hash) DO NOTHING RETURNING id""",
             (url, h, source, oid, (title or "")[:500] or None, (snippet or "")[:2000] or None, _dt(published), tag))
    return bool(row)


def _get(url, timeout=15):
    return httpx.get(url, headers=HEADERS, timeout=timeout, follow_redirects=True)


# ------------------------------------------------------------------ discovery: outlet feeds and sitemaps

def feed_outlet(outlet_id, days=3):
    o = q1("SELECT * FROM media_outlets WHERE id=%s", (outlet_id,))
    if not o or not o["active"]:
        return {"skipped": True}
    urls = list(o["rss_urls"] or [])
    site = (o["website"] or "").split("/")[0]
    if not urls and site:
        urls = [f"https://{site}/feed/"]
    since = datetime.now(timezone.utc) - timedelta(days=days)
    added, seen, errors = 0, 0, []
    for u in urls:
        name = f"RSS {o['name']}"
        try:
            r = _get(u, timeout=12)
            r.raise_for_status()
            feed = feedparser.parse(r.content)
            if not feed.entries and b"<urlset" in r.content[:2000]:
                feed.entries = []  # sitemap handled below
            for e in feed.entries[:80]:
                pub = _dt(e.get("published_parsed") or e.get("updated_parsed") or e.get("published"))
                if pub and pub < since:
                    continue
                seen += 1
                summary = re.sub(r"<[^>]+>", " ", e.get("summary") or "").strip()
                added += add_pending(e.get("link"), "rss", title=e.get("title"), snippet=summary, published=pub,
                                     outlet_id=o["id"])
            health(name, True, len(feed.entries))
        except Exception as ex:
            errors.append(f"{u}: {str(ex)[:120]}")
            health(name, False, error=str(ex))
    if o.get("sitemap_url"):
        added += _sitemap(o, since)
    return {"outlet": o["name"], "seen": seen, "queued": added, "errors": errors}


def _sitemap(o, since):
    try:
        r = _get(o["sitemap_url"], timeout=12)
        added = 0
        for loc, lastmod in re.findall(r"<loc>([^<]+)</loc>(?:\s*<lastmod>([^<]+)</lastmod>)?", r.text)[:200]:
            d = _dt(lastmod)
            if d and d < since:
                continue
            added += add_pending(loc.strip(), "sitemap", published=d, outlet_id=o["id"])
        return added
    except Exception:
        return 0


# ------------------------------------------------------------------ discovery: Google News (links resolved)

def _gn_id(url):
    m = re.search(r"/(?:rss/)?articles/([^?/]+)", url)
    return m.group(1) if m else None


def decode_google_news(url, client=None):
    """Resolve a news.google.com/rss/articles/<id> link to the publisher URL.
    1) Old-style ids embed the URL in base64; 2) new-style ids (AU_yqL…) need the signature + timestamp from the
    article page and one batchexecute call (the method used by the open-source googlenewsdecoder)."""
    gid = _gn_id(url)
    if not gid:
        return None
    try:
        raw = base64.urlsafe_b64decode(gid + "=" * (-len(gid) % 4))
        m = re.search(rb"(https?://[\x21-\x7e]+)", raw)
        if m and b"AU_yqL" not in raw[:10] and not gid.startswith("AU_yqL"):
            return m.group(1).decode("utf-8", "ignore").split("\xd2")[0]
    except Exception:
        pass
    c = client or httpx.Client(headers=HEADERS, timeout=12, follow_redirects=True)
    try:
        page = c.get(f"https://news.google.com/rss/articles/{gid}")
        sg = re.search(r'data-n-a-sg="([^"]+)"', page.text)
        ts = re.search(r'data-n-a-ts="([^"]+)"', page.text)
        if not (sg and ts):
            return None
        inner = ('["garturlreq",[["X","X",["X","X"],null,null,1,1,"US:en",null,1,null,null,null,null,null,0,1],'
                 f'"X","X",1,[1,1,1],1,1,null,0,0,null,0],"{gid}",{ts.group(1)},"{sg.group(1)}"]')
        req = json.dumps([[["Fbv4je", inner, None, "generic"]]])
        r = c.post("https://news.google.com/_/DotsSplashUi/data/batchexecute",
                   data={"f.req": req}, headers={"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"})
        body = r.text.split("\n\n", 1)[1]
        parsed = json.loads(body)[:-2]
        return json.loads(parsed[0][2])[1]
    except Exception as e:
        log.info("google news decode failed: %s", e)
        return None
    finally:
        if client is None:
            c.close()


def google_news(term, edition, days=2, limit=40):
    label, hl, gl, ceid = next(e for e in GOOGLE_EDITIONS if e[0] == edition)
    url = (f"https://news.google.com/rss/search?q={quote_plus(term + f' when:{days}d')}"
           f"&hl={hl}&gl={gl}&ceid={ceid}")
    name = f"Google News {label}: {term}"
    t0 = time.time()
    try:
        r = _get(url)
        r.raise_for_status()
        entries = feedparser.parse(r.content).entries[:limit]
        health(name, True, len(entries))
    except Exception as e:
        health(name, False, error=str(e))
        raise
    resolved, failed, queued = 0, 0, 0
    with httpx.Client(headers=HEADERS, timeout=10, follow_redirects=True) as c:
        for e in entries:
            if time.time() - t0 > 45:
                break
            title = re.sub(r"\s+-\s+[^-]+$", "", e.get("title") or "")
            real = decode_google_news(e.get("link", ""), c)
            if not real:
                failed += 1
                continue
            resolved += 1
            queued += add_pending(real, "google_news", title=title, published=e.get("published_parsed"),
                                  snippet=re.sub(r"<[^>]+>", " ", e.get("summary") or "").strip() or None)
    return {"term": term, "edition": edition, "entries": len(entries), "resolved": resolved, "unresolved": failed,
            "queued": queued}


# ------------------------------------------------------------------ discovery: Serper (date range, site:)

def serper(query, *, date_from=None, date_to=None, num=20, tag=None, endpoint="search"):
    """Google Search via Serper. date_from/date_to are dates (MYT). One query = 1 unit against the cap."""
    if not config.SERPER_API_KEY:
        return {"skipped": "SERPER_API_KEY not configured"}
    spend.guard("serper", 1)
    body = {"q": query, "gl": "my", "hl": "en", "num": num}
    if date_from and date_to:
        body["tbs"] = f"cdr:1,cd_min:{date_from.month}/{date_from.day}/{date_from.year}," \
                      f"cd_max:{date_to.month}/{date_to.day}/{date_to.year}"
    r = httpx.post(f"https://google.serper.dev/{endpoint}", json=body, timeout=20,
                   headers={"X-API-KEY": config.SERPER_API_KEY, "Content-Type": "application/json"})
    spend.record("serper", 1, 0.0, note=query[:180])
    r.raise_for_status()
    data = r.json()
    results = data.get("organic", []) + data.get("news", [])
    queued, found = 0, []
    for res in results:
        link = res.get("link")
        if not link:
            continue
        found.append(canonical(link))
        queued += add_pending(link, "serper", title=res.get("title"), snippet=res.get("snippet"),
                              published=res.get("date"), tag=tag)
    return {"query": query, "results": len(results), "queued": queued, "urls": found}


# ------------------------------------------------------------------ discovery: GDELT (best effort)

def gdelt(query, date_from, date_to, tag=None, maxrecords=75):
    url = ("https://api.gdeltproject.org/api/v2/doc/doc?mode=artlist&format=json&sort=datedesc"
           f"&maxrecords={maxrecords}&query={quote_plus(query)}"
           f"&startdatetime={date_from:%Y%m%d}000000&enddatetime={date_to:%Y%m%d}235959")
    r = httpx.get(url, timeout=25, headers=HEADERS)
    r.raise_for_status()
    try:
        arts = r.json().get("articles", [])
    except ValueError:
        return {"query": query, "results": 0, "note": r.text[:200]}
    queued, found = 0, []
    for a in arts:
        found.append(canonical(a["url"]))
        queued += add_pending(a["url"], "gdelt", title=a.get("title"), published=a.get("seendate"), tag=tag)
    return {"query": query, "results": len(arts), "queued": queued, "urls": found}


# ------------------------------------------------------------------ fetch and extract

def jina(url):
    """Jina Reader: renders JavaScript and returns markdown. Returns dict(title, text, published) or None."""
    if not config.JINA_API_KEY:
        return None
    spend.guard("jina", 1)
    r = httpx.get(f"https://r.jina.ai/{url}", timeout=40,
                  headers={"Authorization": f"Bearer {config.JINA_API_KEY}", "X-Return-Format": "markdown",
                           "X-Timeout": "25"})
    spend.record("jina", 1, 0.0, note=url[:180])
    if r.status_code != 200:
        return None
    t = r.text
    title = re.search(r"^Title:\s*(.+)$", t, re.M)
    pub = re.search(r"^Published Time:\s*(.+)$", t, re.M)
    body = t.split("Markdown Content:", 1)[1] if "Markdown Content:" in t else t
    body = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", body)              # images
    body = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", body)          # links → text
    body = re.sub(r"\n{3,}", "\n\n", body).strip()
    return {"title": title.group(1).strip() if title else None, "text": body,
            "published": _dt(pub.group(1)) if pub else None}


def direct_extract(url):
    import trafilatura
    r = _get(url, timeout=15)
    if r.status_code != 200:
        return None, f"HTTP {r.status_code}"
    doc = trafilatura.bare_extraction(r.text, url=str(r.url), with_metadata=True, include_comments=False,
                                      include_tables=False)
    if not doc:
        return None, "no main text"
    d = doc if isinstance(doc, dict) else (doc.as_dict() if hasattr(doc, "as_dict") else vars(doc))
    pub = _dt(d.get("date"))
    if not pub:
        try:
            from htmldate import find_date
            pub = _dt(find_date(r.text, url=str(r.url)))
        except Exception:
            pub = None
    return {"title": d.get("title"), "text": d.get("text") or "", "author": d.get("author"),
            "published": pub, "image": d.get("image"), "canonical": d.get("url"),
            "language": d.get("language")}, None


def _paywall(url, outlet_id):
    host = ml._host(url)
    for dom, kind in PAYWALLED.items():
        if host == dom or host.endswith("." + dom):
            return kind
    if outlet_id:
        o = q1("SELECT paywall FROM media_outlets WHERE id=%s", (outlet_id,))
        if o and o["paywall"] != "none":
            return o["paywall"]
    return None


def _is_my(url):
    from .ingest.common import is_malaysian
    return is_malaysian(url)


def fetch_pending(limit=10, budget_s=45, tag=None):
    """Fetch a batch of pending URLs in parallel; then run Boolean matching on the new items."""
    t0 = time.time()
    rows = q(f"""UPDATE pending_urls SET status='fetching', attempts=attempts+1, updated_at=now()
                 WHERE id IN (SELECT id FROM pending_urls WHERE (status='pending' OR (status='fetching' AND
                              updated_at < now() - interval '5 minutes')) AND attempts < 3
                              {'AND tag=%s' if tag else ''}
                              ORDER BY created_at LIMIT %s FOR UPDATE SKIP LOCKED) RETURNING *""",
             ((tag, limit) if tag else (limit,)))
    results = {"fetched": 0, "methods": {}, "failed": 0}
    new_ids = []

    # psycopg connections are not thread-safe: extract in threads, but write sequentially
    with ThreadPoolExecutor(max_workers=6) as ex:
        extracted = list(ex.map(lambda p: _extract_only(p), rows))
    for p, data in extracted:
        if time.time() - t0 > budget_s:
            x("UPDATE pending_urls SET status='pending' WHERE id=%s", (p["id"],))
            continue
        try:
            iid, note = _store(p, data)
        except Exception as e:
            iid, note = None, f"error: {str(e)[:120]}"
        if iid:
            results["fetched"] += 1
            results["methods"][note] = results["methods"].get(note, 0) + 1
            if note != "already stored":
                new_ids.append(iid)
            x("UPDATE pending_urls SET status='done', item_id=%s, note=%s, updated_at=now() WHERE id=%s",
              (iid, note, p["id"]))
        else:
            results["failed"] += 1
            x("""UPDATE pending_urls SET status=CASE WHEN attempts>=3 THEN 'failed' ELSE 'pending' END, note=%s,
                 updated_at=now() WHERE id=%s""", (note, p["id"]))
    if new_ids:
        from . import matching
        results["new_matches"] = matching.match_items(new_ids)
    results["remaining"] = q1("SELECT count(*) AS n FROM pending_urls WHERE status='pending'")["n"]
    return results


def _extract_only(p):
    """Network part of fetch_one (thread-safe: no DB writes except spend log via a fresh path)."""
    url = p["url"]
    paywall = _paywall_static(url)
    out = {"paywall": paywall, "method": None, "data": None, "note": None, "jina_used": False}
    if paywall == "hard":
        out["method"] = "snippet_only"
        return p, out
    try:
        data, note = direct_extract(url)
    except Exception as e:
        data, note = None, f"direct: {str(e)[:80]}"
    out["data"], out["note"] = data, note
    if data and len(data["text"]) >= MIN_TEXT:
        out["method"] = "direct"
    elif paywall:
        out["method"] = "snippet_only"
    else:
        out["method"] = "need_jina"
    return p, out


def _paywall_static(url):
    host = ml._host(url)
    for dom, kind in PAYWALLED.items():
        if host == dom or host.endswith("." + dom):
            return kind
    return None


def _store(p, ex):
    """DB part: Jina fallback (spend-guarded, sequential), then insert."""
    data, method, note = ex["data"], ex["method"], ex["note"]
    paywall = ex["paywall"] or _paywall(p["url"], p["outlet_id"])
    if method == "direct" and paywall == "hard":
        method = "snippet_only"
    if method == "need_jina":
        try:
            j = jina(p["url"])
        except spend.SpendCapExceeded as e:
            j, note = None, str(e)
        except Exception as e:
            j, note = None, f"jina: {str(e)[:80]}"
        if j and len(j["text"]) >= MIN_TEXT:
            data = {**(data or {}), "title": (data or {}).get("title") or j["title"], "text": j["text"],
                    "published": (data or {}).get("published") or j["published"]}
            method = "jina"
        else:
            method = "snippet_only"
    if method == "snippet_only":
        data = {**(data or {}), "text": p["snippet"] or ((data or {}).get("text") or "")[:600]}
    return _insert(p, data or {}, method, paywall, note)


def _insert(p, data, method, paywall, note):
    url = p["url"]
    title = data.get("title") or p["title_hint"] or ""
    text = data.get("text") or ""
    if not title and not text:
        return None, note or "nothing extracted"
    pub = data.get("published") or p["published_hint"] or datetime.now(timezone.utc)
    oid = p["outlet_id"] or ml.outlet_for_url(url)
    owner = ml.owner_for_url(url)
    outlet_name = None
    if oid:
        o = q1("SELECT name FROM media_outlets WHERE id=%s", (oid,))
        outlet_name = o and o["name"]
    lang = data.get("language") or guess_language(f"{title} {text[:1500]}")
    if lang and len(lang) > 2:
        lang = lang[:2]
    sh = simhash(text if len(text) > 200 else title)
    h = url_hash(url)
    row = q1("""INSERT INTO items (source_type, platform, url, url_hash, outlet_or_author, title, body, language,
                   published_at, metrics, media_url, is_malaysian_source, title_key, outlet_id, owned_by,
                   extraction_method, word_count, paywall, author, lead_image, canonical_url, simhash, discovered_via)
                VALUES ('news','web',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (url_hash) DO NOTHING RETURNING id""",
             (url, h, outlet_name or ml._host(url), title[:1000], text[:60000], lang, pub, Jsonb({}),
              data.get("image"), bool(oid) or _is_my(url), title_key(title), oid, owner, method,
              len(re.findall(r"\w+", text)) if text else 0, bool(paywall), (data.get("author") or None),
              data.get("image"), data.get("canonical"), sh, p["source"]))
    if not row:
        existing = q1("SELECT id FROM items WHERE url_hash=%s", (h,))
        return (existing["id"] if existing else None), "already stored"
    assign_cluster(row["id"], sh)
    return row["id"], method


# ------------------------------------------------------------------ syndication clusters (SimHash)

def simhash(text, bits=64):
    toks = re.findall(r"\w+", (text or "").lower())
    if len(toks) < 3:
        return None
    shingles = [" ".join(toks[i:i + 3]) for i in range(len(toks) - 2)] or toks
    v = [0] * bits
    for s in shingles:
        hv = int.from_bytes(hashlib.blake2b(s.encode(), digest_size=8).digest(), "big")
        for i in range(bits):
            v[i] += 1 if hv >> i & 1 else -1
    out = 0
    for i in range(bits):
        if v[i] > 0:
            out |= 1 << i
    return out - (1 << 64) if out >= 1 << 63 else out  # store as signed BIGINT


def _ham(a, b):
    return bin((a ^ b) & ((1 << 64) - 1)).count("1")


def assign_cluster(item_id, sh, max_dist=6):
    """Near-duplicate bodies (Hamming distance ≤ 6 of 64 ≈ >0.9 similarity) share a story_cluster_id
    (the id of the earliest item in the cluster)."""
    if sh is None:
        x("UPDATE items SET story_cluster_id=id WHERE id=%s", (item_id,))
        return item_id
    rows = q("""SELECT id, simhash, story_cluster_id FROM items WHERE simhash IS NOT NULL AND id<>%s
                AND source_type='news' AND fetched_at > now() - interval '21 days'""", (item_id,))
    best = None
    for r in rows:
        if _ham(r["simhash"], sh) <= max_dist:
            best = r["story_cluster_id"] or r["id"]
            break
    cid = best or item_id
    x("UPDATE items SET story_cluster_id=%s WHERE id=%s", (cid, item_id))
    return cid
