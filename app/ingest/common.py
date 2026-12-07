"""Shared helpers for ingestion: URL normalisation, fingerprints, Malaysian sources, de-dup, insert."""
from __future__ import annotations

import difflib
import hashlib
import re
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from psycopg.types.json import Jsonb

from ..db import q, q1, x

MALAYSIAN_DOMAINS = {
    "thestar.com.my", "nst.com.my", "malaymail.com", "freemalaysiatoday.com", "bernama.com", "malaysiakini.com",
    "theedgemalaysia.com", "theedgemarkets.com", "bharian.com.my", "sinarharian.com.my", "utusan.com.my",
    "sinchew.com.my", "chinapress.com.my", "orientaldaily.com.my", "paultan.org", "carlist.my", "wapcar.my",
    "thesun.my", "hmetro.com.my", "kosmo.com.my", "astroawani.com", "says.com", "soyacincau.com", "zigwheels.my",
    "motoqar.com", "autobuzz.my", "careta.my", "dsf.my", "theborneopost.com", "dailyexpress.com.my",
    "thevibes.com", "nanyang.com", "guangming.com.my", "kwongwah.com.my", "malaysiandigest.com", "bfm.my",
    "businesstoday.com.my", "theiskandar.com", "focusmalaysia.my", "harakahdaily.net", "mstar.com.my",
    "beritaharian.my", "piston.my", "carz.com.my", "lowyat.net", "soyacincau.com", "piam.org.my", "liam.org.my", "bnm.gov.my", "mtamalaysia.com.my",
}

TRACKING_PARAMS = re.compile(r"^(utm_|fbclid|gclid|ocid|cmpid|ref$|source$|igshid|si$|_ga|mc_|ito$|cid$|share$)")


def normalise_url(url: str) -> str:
    try:
        p = urlparse(url.strip())
    except ValueError:
        return url.strip()
    host = (p.hostname or "").lower()
    if host.startswith("www.") or host.startswith("m.") or host.startswith("amp."):
        host = host.split(".", 1)[1]
    query = urlencode(sorted((k, v) for k, v in parse_qsl(p.query)
                             if not TRACKING_PARAMS.match(k.lower()) and k.lower() not in ("amp", "outputtype", "output")))
    path = re.sub(r"/+$", "", p.path) or "/"
    path = re.sub(r"(/amp|\.amp)$", "", path) or "/"  # resolve AMP versions to the canonical article
    return urlunparse(("https", host, path, "", query, ""))


def url_hash(url: str) -> str:
    return hashlib.sha256(normalise_url(url).encode()).hexdigest()


def domain_of(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def is_malaysian(url: str) -> bool:
    host = domain_of(url)
    if host.endswith(".my"):
        return True
    return any(host == d or host.endswith("." + d) for d in MALAYSIAN_DOMAINS)


def title_key(title: str) -> str:
    t = (title or "").lower()
    t = re.sub(r"\s+[-|–]\s+[^-|–]{2,40}$", "", t)  # drop " - Outlet name" suffix (Google News style)
    t = re.sub(r"[^\w\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


class Deduper:
    """Exact URL fingerprint + near-duplicate title check against the last 10 days."""

    def __init__(self):
        rows = q("SELECT url_hash, title_key FROM items WHERE fetched_at > now() - interval '10 days'")
        self.hashes = {r["url_hash"] for r in rows}
        self.titles = [r["title_key"] for r in rows if r["title_key"]]
        self.rejected = {r["url_hash"] for r in q("SELECT DISTINCT url_hash FROM rejected_fingerprints")}

    def seen(self, h: str, tkey: str | None, check_title=True) -> bool:
        if h in self.hashes or h in self.rejected:
            return True
        if q1("SELECT 1 FROM items WHERE url_hash=%s", (h,)):
            return True
        if check_title and tkey and len(tkey) > 25:
            prefix = tkey[:12]
            for t in self.titles:
                if t == tkey or (t[:12] == prefix and difflib.SequenceMatcher(None, t, tkey).ratio() >= 0.9):
                    return True
        return False

    def add(self, h, tkey):
        self.hashes.add(h)
        if tkey:
            self.titles.append(tkey)


def insert_item(*, source_type, platform, url, title, body, outlet, language, published_at, metrics=None,
                media_url=None, malaysian=None, is_sample=False, check_title=True, deduper: Deduper | None = None):
    """Insert an item once. Returns the new id, or None if it is a duplicate / previously rejected."""
    h = url_hash(url)
    tkey = title_key(title) if source_type == "news" else None
    if deduper and deduper.seen(h, tkey, check_title):
        return None
    if published_at and published_at.tzinfo is None:
        published_at = published_at.replace(tzinfo=timezone.utc)
    row = q1("""INSERT INTO items (source_type, platform, url, url_hash, outlet_or_author, title, body, language,
                  published_at, metrics, media_url, is_malaysian_source, is_sample, title_key)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (url_hash) DO NOTHING RETURNING id""",
             (source_type, platform, url, h, outlet, title, body, language, published_at or datetime.now(timezone.utc),
              Jsonb(metrics or {}), media_url, is_malaysian(url) if malaysian is None else malaysian, is_sample, tkey))
    if deduper:
        deduper.add(h, tkey)
    return row["id"] if row else None


def update_metrics(url, metrics):
    x("UPDATE items SET metrics = metrics || %s WHERE url_hash=%s", (Jsonb(metrics), url_hash(url)))


def health(source, ok, count=0, error=None):
    if ok:
        x("""INSERT INTO source_health (source, last_success, last_attempt, last_count, last_error)
             VALUES (%s, now(), now(), %s, NULL)
             ON CONFLICT (source) DO UPDATE SET last_success=now(), last_attempt=now(), last_count=EXCLUDED.last_count,
               last_error=NULL""", (source, count))
    else:
        x("""INSERT INTO source_health (source, last_attempt, last_error) VALUES (%s, now(), %s)
             ON CONFLICT (source) DO UPDATE SET last_attempt=now(), last_error=EXCLUDED.last_error""",
          (source, (error or "")[:500]))


def guess_language(text: str) -> str:
    if not text:
        return "en"
    cjk = sum(1 for c in text if "一" <= c <= "鿿")
    if cjk > 5 or cjk > len(text) * 0.2:
        return "zh"
    malay = len(re.findall(r"\b(yang|dan|untuk|dengan|ini|itu|kepada|baharu|akan|telah|dalam|tidak)\b", text.lower()))
    return "ms" if malay >= 2 else "en"
