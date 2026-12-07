"""Media list: the source library (spec 3.2, 9). Outlets, their domains and their social handles.
Every item gets outlet_id when its domain or handle is on the list; owned domains/handles are tagged per client."""
from __future__ import annotations

import csv
import io
import re
from functools import lru_cache
from urllib.parse import parse_qs, urlparse

from .db import q, q1, x

PLATFORMS = ("instagram", "facebook", "tiktok", "youtube", "x")

# Six outlets supplied by Thanuj with verified handles (spec section 9)
VERIFIED_SEED = [
    dict(name="Carlist.my", type="motoring", website="carlist.my", tier=1, language="en", beat="auto",
         rss=["https://www.carlist.my/news/feed"],
         instagram="carlistmy", facebook="Carlist.my", tiktok="carlistmy", youtube="@carlist_my"),
    dict(name="Hans Cheong (Carlist editor)", type="journalist", website=None, tier=2, language="en", beat="auto",
         instagram="hans.cheong.my"),
    dict(name="Paul Tan's Automotive News", type="motoring", website="paultan.org", tier=1, language="en", beat="auto",
         rss=["https://paultan.org/feed/"],
         instagram="paultancars", facebook="paultanautonews", tiktok="paultancars", youtube="@paultanautonews"),
    dict(name="Careta.my", type="motoring", website="careta.my", tier=2, language="ms", beat="auto",
         rss=["https://careta.my/feed/"],
         instagram="careta_malaysia", facebook="caretadotmy", tiktok="caretamalaysia", youtube="@CaretaTV"),
    dict(name="Hezeri Samsuri", type="journalist", website=None, tier=2, language="ms", beat="auto",
         instagram="hezerisamsuri", facebook="hezeri.samsuri.2025"),
    dict(name="SoyaCincau", type="tech_lifestyle", website="soyacincau.com", tier=2, language="en", beat="tech",
         rss=["https://soyacincau.com/feed/"],
         instagram="mysoyacincau", facebook="mysoyacincau", tiktok="soyacincautiktok", youtube="@soyacincautv"),
]

# Website + RSS seeds (social handles come from the xlsx import, verified=false)
SITE_SEED = [
    ("The Star", "newspaper", "thestar.com.my", 1, "en", "metered", ["https://www.thestar.com.my/rss/News/Nation", "https://www.thestar.com.my/rss/Business/Business-News"]),
    ("New Straits Times", "newspaper", "nst.com.my", 1, "en", "none", ["https://www.nst.com.my/feed"]),
    ("Malay Mail", "digital_news", "malaymail.com", 1, "en", "none", ["https://www.malaymail.com/feed/rss/malaysia"]),
    ("Free Malaysia Today", "digital_news", "freemalaysiatoday.com", 1, "en", "none", ["https://www.freemalaysiatoday.com/feed/"]),
    ("Bernama", "newspaper", "bernama.com", 1, "en", "none", ["https://www.bernama.com/en/rssfeed.php"]),
    ("Malaysiakini", "digital_news", "malaysiakini.com", 1, "en", "hard", ["https://www.malaysiakini.com/rss/en/news.rss"]),
    ("The Edge Malaysia", "business", "theedgemalaysia.com", 1, "en", "metered", ["https://theedgemalaysia.com/rss"]),
    ("theSun", "newspaper", "thesun.my", 1, "en", "none", ["https://thesun.my/rss"]),
    ("Business Today", "business", "businesstoday.com.my", 2, "en", "none", ["https://www.businesstoday.com.my/feed/"]),
    ("The Malaysian Reserve", "business", "themalaysianreserve.com", 2, "en", "none", ["https://themalaysianreserve.com/feed/"]),
    ("Focus Malaysia", "business", "focusmalaysia.my", 2, "en", "none", ["https://focusmalaysia.my/feed/"]),
    ("Berita Harian", "newspaper", "bharian.com.my", 1, "ms", "none", ["https://www.bharian.com.my/feed"]),
    ("Harian Metro", "newspaper", "hmetro.com.my", 1, "ms", "none", ["https://www.hmetro.com.my/feed"]),
    ("Sinar Harian", "newspaper", "sinarharian.com.my", 1, "ms", "none", ["https://www.sinarharian.com.my/rssFeed/211"]),
    ("Utusan Malaysia", "newspaper", "utusan.com.my", 1, "ms", "metered", ["https://www.utusan.com.my/feed/"]),
    ("Kosmo", "newspaper", "kosmo.com.my", 2, "ms", "none", ["https://www.kosmo.com.my/feed/"]),
    ("RTM Berita", "broadcaster", "berita.rtm.gov.my", 1, "ms", "none", []),
    ("Sin Chew Daily", "newspaper", "sinchew.com.my", 1, "zh", "none", ["https://www.sinchew.com.my/feed/"]),
    ("China Press", "newspaper", "chinapress.com.my", 1, "zh", "none", ["https://www.chinapress.com.my/feed/"]),
    ("Oriental Daily", "newspaper", "orientaldaily.com.my", 1, "zh", "none", ["https://www.orientaldaily.com.my/feed"]),
    ("Nanyang Siang Pau", "newspaper", "enanyang.my", 2, "zh", "none", ["https://www.enanyang.my/feed"]),
    ("Insurance Info", "insurance_trade", "insuranceinfo.com.my", 2, "en", "none", ["https://insuranceinfo.com.my/feed/"]),
    ("Marketech APAC", "business", "marketech-apac.com", 2, "en", "none", ["https://marketech-apac.com/feed/"]),
    ("Insurance Asia", "insurance_trade", "insuranceasia.com", 2, "en", "none", ["https://insuranceasia.com/rss"]),
    ("Asia Insurance Review", "insurance_trade", "asiainsurancereview.com", 2, "en", "metered", []),
    ("Juniper's Journal", "business", "junipersjournal.com", 3, "en", "none", ["https://junipersjournal.com/feed/"]),
    ("WapCar", "motoring", "wapcar.my", 2, "en", "none", ["https://www.wapcar.my/rss"]),
    ("Piston", "motoring", "thepistonshow.com", 2, "en", "none", ["https://thepistonshow.com/feed/", "https://piston.my/feed/"]),
    ("Zigwheels", "motoring", "zigwheels.my", 2, "en", "none", ["https://www.zigwheels.my/rss"]),
    ("BigWheels", "motoring", "bigwheels.my", 3, "en", "none", ["https://www.bigwheels.my/feed/"]),
    ("Autofreaks", "motoring", "autofreaks.com", 3, "en", "none", ["https://www.autofreaks.com/feed/"]),
    ("Motoqar", "motoring", "motoqar.com", 3, "ms", "none", ["https://www.motoqar.com/feed/"]),
    ("Roda Roda", "motoring", "rodaroda.my", 3, "ms", "none", []),
]
EXTRA_DOMAINS = {"thepistonshow.com": ["piston.my"], "theedgemalaysia.com": ["theedgemarkets.com"],
                 "zigwheels.my": ["zigwheels.com.my"]}

OWNED = {
    "bmw": {"domains": ["bmw.com.my", "mini.my", "bmw-motorrad.com.my"],
            "handles": [("instagram", "bmwmalaysia"), ("instagram", "minimalaysia"), ("instagram", "bmwmotorradmalaysia"),
                        ("facebook", "BMWMalaysia"), ("facebook", "MINIMalaysia"), ("facebook", "BMWMotorradMalaysia"),
                        ("tiktok", "bmwmalaysia"), ("youtube", "@BMWMalaysia")]},
    "zurich": {"domains": ["zurich.com.my"],
               "handles": [("instagram", "zurichmalaysia"), ("facebook", "ZurichMalaysia"), ("tiktok", "zurichmalaysia"),
                           ("youtube", "@ZurichMalaysia")]},
}


def name_key(name: str) -> str:
    return re.sub(r"[^a-z0-9一-鿿]+", "", (name or "").lower())


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")[:60]


def split_website(url):
    """'https://www.nst.com.my/cbt' -> ('nst.com.my', '/cbt')"""
    if not url or not str(url).strip() or str(url).strip() in ("—", "-"):
        return None, None
    u = str(url).strip()
    if "://" not in u:
        u = "https://" + u
    p = urlparse(u)
    host = (p.hostname or "").lower()
    host = host[4:] if host.startswith("www.") else host
    path = p.path.rstrip("/")
    return (host or None), (path or None)


def handle_from_url(platform, url):
    """Parse a handle from a profile URL (or accept a bare handle)."""
    if not url:
        return None
    u = str(url).strip()
    if u in ("—", "-", "N/A", "n/a") or not u:
        return None
    if "://" not in u and "/" not in u:
        h = u.lstrip("@")
        return ("@" + h) if platform == "youtube" else h
    if "://" not in u:
        u = "https://" + u
    p = urlparse(u)
    parts = [s for s in p.path.split("/") if s]
    if platform == "facebook" and parts and parts[0] == "profile.php":
        return "id:" + (parse_qs(p.query).get("id", [""])[0])
    if not parts:
        return None
    if platform == "youtube":
        if parts[0].startswith("@"):
            return parts[0]
        if parts[0] in ("channel", "c", "user") and len(parts) > 1:
            return f"{parts[0]}/{parts[1]}"
        return "@" + parts[0]
    if platform == "facebook" and parts[0] in ("pages", "people") and len(parts) > 1:
        return parts[-1] if parts[-1].isdigit() else parts[1]
    h = parts[0].lstrip("@")
    if platform == "tiktok" and not parts[0].startswith("@"):
        return None
    return h or None


def handle_url(platform, handle):
    h = handle.lstrip("@")
    return {"instagram": f"https://www.instagram.com/{h}/",
            "facebook": f"https://www.facebook.com/{h}" if not handle.startswith("id:") else
                        f"https://www.facebook.com/profile.php?id={handle[3:]}",
            "tiktok": f"https://www.tiktok.com/@{h}",
            "youtube": f"https://www.youtube.com/{handle if handle.startswith(('@', 'channel/', 'c/', 'user/')) else '@' + h}",
            "x": f"https://x.com/{h}"}[platform]


def upsert_outlet(*, name, type="digital_news", website=None, section=None, tier=2, language=None, beat=None,
                  paywall="none", rss=None, source="seed", notes=None):
    """Idempotent: match on domain (+section hint) first, then on normalised name."""
    nk = name_key(name)
    row = None
    if website:
        row = q1("""SELECT o.* FROM media_outlets o JOIN outlet_domains d ON d.outlet_id=o.id
                    WHERE d.domain=%s AND COALESCE(d.section_hint,'')=%s LIMIT 1""", (website, section or ""))
    if not row:
        row = q1("SELECT * FROM media_outlets WHERE name_key=%s ORDER BY id LIMIT 1", (nk,))
    site = website + (section or "") if website else None
    if row:
        x("""UPDATE media_outlets SET website=COALESCE(website,%s), language=COALESCE(language,%s), beat=COALESCE(beat,%s),
             rss_urls=CASE WHEN cardinality(rss_urls)=0 THEN %s ELSE rss_urls END, updated_at=now() WHERE id=%s""",
          (site, language, beat, rss or [], row["id"]))
        oid = row["id"]
        created = False
    else:
        slug = slugify(name) or nk
        if q1("SELECT 1 FROM media_outlets WHERE slug=%s", (slug,)):
            slug = f"{slug}-{(website or 'x').split('.')[0]}"
            if q1("SELECT 1 FROM media_outlets WHERE slug=%s", (slug,)):
                slug = f"{slug}-{abs(hash(name + str(website))) % 10000}"
        oid = q1("""INSERT INTO media_outlets (name, name_key, slug, type, website, tier, language, beat, paywall, rss_urls,
                    source, notes) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                 (name, nk, slug, type, site, tier, language, beat, paywall, rss or [], source, notes))["id"]
        created = True
    if website:
        x("""INSERT INTO outlet_domains (outlet_id, domain, section_hint) VALUES (%s,%s,%s)
             ON CONFLICT DO NOTHING""", (oid, website, section))
    return oid, created


def set_handle(oid, platform, handle, verified=False, force=False):
    if not handle:
        return False
    url = handle_url(platform, handle)
    if force:
        x("""INSERT INTO outlet_handles (outlet_id, platform, handle, url, verified) VALUES (%s,%s,%s,%s,%s)
             ON CONFLICT (outlet_id, platform, handle) DO UPDATE SET verified=EXCLUDED.verified, url=EXCLUDED.url""",
          (oid, platform, handle, url, verified))
    else:
        # never downgrade a verified handle
        x("""INSERT INTO outlet_handles (outlet_id, platform, handle, url, verified) VALUES (%s,%s,%s,%s,%s)
             ON CONFLICT (outlet_id, platform, handle) DO UPDATE SET verified = outlet_handles.verified OR EXCLUDED.verified""",
          (oid, platform, handle, url, verified))
    col = platform
    x(f"UPDATE media_outlets SET {col}=COALESCE({col}, %s) WHERE id=%s", (handle, oid))
    return True


def seed():
    out = {"verified_outlets": 0, "site_outlets": 0, "owned_domains": 0}
    for s in VERIFIED_SEED:
        oid, _ = upsert_outlet(name=s["name"], type=s["type"], website=s.get("website"), tier=s["tier"],
                               language=s["language"], beat=s["beat"], rss=s.get("rss"))
        for p in PLATFORMS:
            if s.get(p):
                set_handle(oid, p, s[p], verified=True, force=True)
        out["verified_outlets"] += 1
    for name, typ, dom, tier, lang, paywall, rss in SITE_SEED:
        oid, _ = upsert_outlet(name=name, type=typ, website=dom, tier=tier, language=lang, paywall=paywall, rss=rss,
                               beat={"motoring": "auto", "business": "business", "insurance_trade": "business",
                                     "broadcaster": "broadcast"}.get(typ, "news"))
        x("UPDATE media_outlets SET paywall=%s WHERE id=%s", (paywall, oid))
        for extra in EXTRA_DOMAINS.get(dom, []):
            x("INSERT INTO outlet_domains (outlet_id, domain) VALUES (%s,%s) ON CONFLICT DO NOTHING", (oid, extra))
        out["site_outlets"] += 1
    for slug, o in OWNED.items():
        acc = q1("SELECT id FROM accounts WHERE slug=%s", (slug,))
        if not acc:
            continue
        for d in o["domains"]:
            x("INSERT INTO client_owned_domains VALUES (%s,%s) ON CONFLICT DO NOTHING", (acc["id"], d))
            out["owned_domains"] += 1
        for p, h in o["handles"]:
            x("INSERT INTO client_owned_handles VALUES (%s,%s,%s) ON CONFLICT DO NOTHING", (acc["id"], p, h))
    # v3: the brands' own social accounts are never collected
    x("UPDATE collection_terms SET confirmed=FALSE WHERE type='account' AND platform<>'news'")
    lookup_cache_clear()
    return out


# ------------------------------------------------------------------ lookups

@lru_cache(maxsize=1)
def _domain_map():
    rows = q("SELECT domain, outlet_id FROM outlet_domains ORDER BY section_hint NULLS FIRST")
    m = {}
    for r in rows:
        m.setdefault(r["domain"], r["outlet_id"])
    return m


@lru_cache(maxsize=1)
def _handle_map():
    return {(r["platform"], r["handle"].lower().lstrip("@")): r["outlet_id"]
            for r in q("SELECT platform, handle, outlet_id FROM outlet_handles")}


@lru_cache(maxsize=1)
def _owned_maps():
    doms = {r["domain"]: r["account_id"] for r in q("SELECT * FROM client_owned_domains")}
    hands = {(r["platform"], r["handle"].lower().lstrip("@")): r["account_id"] for r in q("SELECT * FROM client_owned_handles")}
    return doms, hands


def lookup_cache_clear():
    _domain_map.cache_clear()
    _handle_map.cache_clear()
    _owned_maps.cache_clear()


def _host(url):
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def outlet_for_url(url):
    host = _host(url)
    m = _domain_map()
    while host:
        if host in m:
            return m[host]
        if "." not in host:
            break
        host = host.split(".", 1)[1]
    return None


def outlet_for_handle(platform, handle):
    return _handle_map().get((platform, (handle or "").lower().lstrip("@")))


def owner_for_url(url):
    host = _host(url)
    doms, _ = _owned_maps()
    while host:
        if host in doms:
            return doms[host]
        if "." not in host:
            break
        host = host.split(".", 1)[1]
    return None


def owner_for_handle(platform, handle):
    return _owned_maps()[1].get((platform, (handle or "").lower().lstrip("@")))


def tag_items(ids=None):
    """Set outlet_id / owned_by on items (all, or the given ids) from the media list and owned lists."""
    rows = q("SELECT id, url, platform, outlet_or_author FROM items" + (" WHERE id = ANY(%s)" if ids else ""),
             (list(ids),) if ids else None)
    n = 0
    for r in rows:
        if r["platform"] in PLATFORMS:
            oid = outlet_for_handle(r["platform"], r["outlet_or_author"])
            own = owner_for_handle(r["platform"], r["outlet_or_author"])
        else:
            oid, own = outlet_for_url(r["url"]), owner_for_url(r["url"])
        if oid or own:
            x("UPDATE items SET outlet_id=COALESCE(%s, outlet_id), owned_by=COALESCE(%s, owned_by) WHERE id=%s",
              (oid, own, r["id"]))
            n += 1
    return n


# ------------------------------------------------------------------ CSV

CSV_FIELDS = ["id", "name", "type", "language", "tier", "beat", "website", "rss_urls", "sitemap_url", "paywall",
              "instagram", "facebook", "tiktok", "youtube", "x", "country", "notes", "active"]


def export_csv():
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=CSV_FIELDS)
    w.writeheader()
    for r in q("SELECT * FROM media_outlets ORDER BY name"):
        row = {k: r.get(k) for k in CSV_FIELDS}
        row["rss_urls"] = " ".join(r.get("rss_urls") or [])
        w.writerow(row)
    return buf.getvalue()


def import_csv(text):
    n = 0
    for row in csv.DictReader(io.StringIO(text)):
        if not (row.get("name") or "").strip():
            continue
        dom, section = split_website(row.get("website"))
        oid, _ = upsert_outlet(name=row["name"].strip(), type=row.get("type") or "digital_news", website=dom,
                               section=section, tier=int(row.get("tier") or 2), language=row.get("language") or None,
                               beat=row.get("beat") or None, paywall=row.get("paywall") or "none",
                               rss=(row.get("rss_urls") or "").split(), source="csv", notes=row.get("notes") or None)
        x("""UPDATE media_outlets SET type=%s, tier=%s, paywall=%s, notes=%s, active=%s,
             rss_urls=CASE WHEN %s<>'' THEN string_to_array(%s,' ') ELSE rss_urls END WHERE id=%s""",
          (row.get("type") or "digital_news", int(row.get("tier") or 2), row.get("paywall") or "none",
           row.get("notes") or None, (row.get("active") or "true").lower() not in ("false", "0", "no"),
           row.get("rss_urls") or "", row.get("rss_urls") or "", oid))
        for p in PLATFORMS:
            h = handle_from_url(p, row.get(p))
            if h:
                set_handle(oid, p, h)
        n += 1
    lookup_cache_clear()
    return n
