"""Test scenarios (spec 10): run end to end with TEST_MODE caps and score against ground truth."""
from __future__ import annotations

import csv
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from flask import render_template
from psycopg.types.json import Jsonb

from .db import q, q1, x
from .ingest.common import normalise_url, url_hash

ROOT = Path(__file__).resolve().parents[1]
MYT = timezone(timedelta(hours=8))

SCHEMA = """
CREATE TABLE IF NOT EXISTS scenario_runs (
  id SERIAL PRIMARY KEY,
  scenario TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'score',     -- start | score
  detail JSONB,
  score JSONB,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""

B_SITES = ["theedgemalaysia.com", "thestar.com.my", "thesun.my", "insuranceinfo.com.my", "marketech-apac.com",
           "junipersjournal.com", "berita.rtm.gov.my", "nst.com.my", "malaymail.com", "freemalaysiatoday.com",
           "bernama.com", "businesstoday.com.my", "themalaysianreserve.com", "focusmalaysia.my", "insuranceasia.com",
           "asiainsurancereview.com", "bharian.com.my", "sinarharian.com.my", "utusan.com.my", "zurich.com.my"]

SCENARIOS = {
    "B": {
        "name": "Zurich: 2 September 2026 campaign launch and MediAsas comments",
        "account": "zurich", "from": date(2026, 9, 2), "to": date(2026, 9, 10), "first": "articles",
        "searches": ["Company", "MediAsas commentary"],
        "truth_file": "tests/ground_truth/zurich_sep2.csv",
        "queries": ['"Zurich Malaysia"', '"Zurich" "MediAsas"', '"Junior Cho" Zurich', '"Ready For Every Change" Zurich',
                    '"Care For What Matters" Zurich', '"Zurich" "Travel Guard Pro"', 'MediAsas insurans Zurich',
                    '"Zurich Takaful" Malaysia', '苏黎世 马来西亚 保险'],
        "site_query": '"Zurich"',
        "gdelt": ['"Zurich Malaysia"', 'MediAsas'],
        "targets": {"recall": 0.8, "tags": 0.8},
    },
    "A": {
        "name": "BMW: New BMW i3 and M350 media drive in France (social-first)",
        "account": "bmw", "from": date(2026, 10, 18), "to": date(2026, 11, 23), "first": "social",
        "searches": ["Neue Klasse 3 Series media drive (France, Oct 2026)"],
        "truth_file": "tests/ground_truth/bmw_france_drive.xlsx",
        "outlets": ["Carlist.my", "Hans Cheong (Carlist editor)", "Paul Tan's Automotive News", "Careta.my",
                    "Hezeri Samsuri", "SoyaCincau"],
        "expected": {"facebook": 24, "instagram": 22, "youtube": 15, "tiktok": 14},
        "targets": {"youtube": 0.9, "tiktok": 0.8, "instagram": 0.7, "facebook": 0.5, "precision": 0.9},
        "queries": ['"BMW i3" Marseille', '"BMW M350"', '"Neue Klasse" "3 Series" drive'],
        "sites": ["paultan.org", "carlist.my", "careta.my", "soyacincau.com"],
        "exclude": ["Motorrad", "battery recycling", "Denza", "coach driver"],
    },
}


def migrate():
    x(SCHEMA)


# ------------------------------------------------------------------ start (queues jobs; never long-running)

def start(key):
    from .queue import enqueue
    migrate()
    s = SCENARIOS[key]
    tag = f"scen{key}"
    jobs = []
    df, dt = s["from"].isoformat(), s["to"].isoformat()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M")
    for qy in s.get("queries", []):
        jobs.append(("serper_search", {"q": qy, "from": df, "to": dt, "tag": tag, "num": 20}))
        jobs.append(("serper_search", {"q": qy, "from": df, "to": dt, "tag": tag, "num": 20, "endpoint": "news"}))
    if key == "B":
        for site in B_SITES:
            jobs.append(("serper_search", {"q": f'{s["site_query"]} site:{site}', "from": df, "to": dt, "tag": tag,
                                           "num": 10}))
        for gq in s.get("gdelt", []):
            jobs.append(("gdelt_search", {"q": gq, "from": df, "to": dt, "tag": tag}))
    if key == "A":
        for site in s.get("sites", []):
            jobs.append(("serper_search", {"q": f'("BMW i3" OR "M350" OR "iX4") site:{site}', "from": df, "to": dt,
                                           "tag": tag, "num": 10}))
        jobs.append(("social_collect", {"outlets": s["outlets"], "from": df, "to": dt, "limit": 60, "tag": tag}))
        jobs.append(("youtube_collect", {"outlets": s["outlets"], "from": df, "to": dt}))
    for i, (t, p) in enumerate(jobs):
        enqueue(t, p, dedupe_key=f"{tag}:{stamp}:{i}", priority=2)
    enqueue("fetch_pending", {"tag": tag}, dedupe_key=f"{tag}:{stamp}:fetch", delay_s=60, priority=3)
    for mins in (10, 25, 45, 90, 180):
        enqueue("scenario_score", {"key": key}, dedupe_key=f"{tag}:{stamp}:score{mins}", delay_s=mins * 60, priority=6)
    x("INSERT INTO scenario_runs (scenario, kind, detail) VALUES (%s,'start',%s)",
      (key, Jsonb({"jobs": len(jobs), "stamp": stamp})))
    return {"queued": len(jobs) + 1, "stamp": stamp}


# ------------------------------------------------------------------ ground truth

def load_truth(key):
    s = SCENARIOS[key]
    p = ROOT / s["truth_file"]
    if not p.exists():
        return None
    rows = []
    if p.suffix == ".csv":
        with open(p, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                rows.append({"url": r["url"], "owned": r.get("owned") == "1", "note": r.get("note", ""),
                             "language": r.get("language"), "platform": r.get("platform") or "web"})
    else:  # Thanuj's coverage tracker: any cell that is a URL
        import openpyxl
        wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
        for ws in wb.worksheets:
            for row in ws.iter_rows(values_only=True):
                for c in row:
                    if isinstance(c, str) and c.startswith("http"):
                        rows.append({"url": c.strip(), "owned": False, "note": ws.title, "platform": _platform_of(c)})
    return rows


def _platform_of(u):
    for p in ("instagram", "tiktok", "facebook", "youtube"):
        if p in u or (p == "youtube" and "youtu.be" in u):
            return p
    return "web"


def _keys(u):
    n = normalise_url(u)
    return {url_hash(n), url_hash(n.rstrip("/")), url_hash(n + "/")}


# ------------------------------------------------------------------ scoring

def _window(s):
    a = datetime.combine(s["from"], datetime.min.time(), tzinfo=MYT)
    b = datetime.combine(s["to"], datetime.max.time(), tzinfo=MYT)
    return a, b


def _account(slug):
    return q1("SELECT * FROM accounts WHERE slug=%s", (slug,))


def _search_ids(acc, names):
    ids = []
    for n in names:
        r = q1("SELECT id FROM searches WHERE account_id=%s AND (name=%s OR (%s='Company' AND category='company'))"
               " ORDER BY id LIMIT 1", (acc["id"], n, n))
        if r:
            ids.append(r["id"])
    return ids


def _diagnose(keys, acc_id):
    """Why a ground-truth URL is missing: rejected by AI, extraction failed, filtered by Boolean, or not collected."""
    hs = list(keys)
    it = q1("SELECT id FROM items WHERE url_hash = ANY(%s) LIMIT 1", (hs,))
    if it:
        m = q1("SELECT 1 FROM matches WHERE item_id=%s AND account_id=%s", (it["id"], acc_id))
        if not m:
            return "filtered by Boolean", it["id"]
        v = q1("SELECT verdict FROM ai_verdicts WHERE item_id=%s AND account_id=%s", (it["id"], acc_id))
        return ("awaiting AI filter" if not v else f"AI: {v['verdict']}"), it["id"]
    if q1("SELECT 1 FROM rejected_fingerprints WHERE url_hash = ANY(%s) AND account_id=%s", (hs, acc_id)):
        return "rejected by AI", None
    p = q1("SELECT status, note FROM pending_urls WHERE url_hash = ANY(%s) LIMIT 1", (hs,))
    if p:
        return ("extraction failed: " + (p["note"] or "")[:80]) if p["status"] == "failed" else f"queued ({p['status']})", None
    return "not collected", None


def score(key, save=False):
    migrate()
    s = SCENARIOS[key]
    acc = _account(s["account"])
    if not acc:
        return {"error": "account missing"}
    w0, w1 = _window(s)
    sids = _search_ids(acc, s["searches"])
    truth = load_truth(key)
    kept = q("""SELECT DISTINCT i.id, i.url, i.url_hash, i.platform, i.source_type, i.title, i.outlet_or_author, i.owned_by,
                       i.outlet_id, i.body, i.metrics, i.published_at, v.verdict, v.enrichment, v.sentiment
                FROM items i JOIN matches m ON m.item_id=i.id AND m.account_id=%s AND m.search_id = ANY(%s)
                LEFT JOIN ai_verdicts v ON v.item_id=i.id AND v.account_id=%s
                WHERE i.published_at BETWEEN %s AND %s""", (acc["id"], sids, acc["id"], w0, w1))
    out = {"scenario": key, "name": s["name"], "at": datetime.now(timezone.utc).isoformat(), "searches": sids,
           "partial_truth": truth is None, "kept": len(kept)}
    by_hash = {r["url_hash"]: r for r in kept}
    if key == "A":
        outlets = {r["id"] for r in q("SELECT id FROM media_outlets WHERE name = ANY(%s)", (s["outlets"],))}
        social = [r for r in kept if r["source_type"] == "social" and r["outlet_id"] in outlets
                  and r["verdict"] != "irrelevant" and not r["owned_by"]]
        per = {}
        for p, exp in s["expected"].items():
            got = [r for r in social if r["platform"] == p]
            per[p] = {"found": len(got), "expected": exp, "recall": round(min(1.0, len(got) / exp), 3),
                      "target": s["targets"][p], "views": sum((r["metrics"] or {}).get("views") or 0 for r in got),
                      "likes": sum((r["metrics"] or {}).get("likes") or 0 for r in got)}
        out["platforms"] = per
        out["articles"] = len([r for r in kept if r["source_type"] == "news"])
        out["ix4"] = len([r for r in social if "ix4" in f"{r['title']} {r['body']}".lower()])
        bad = []
        for r in social:
            txt = f"{r['title']} {r['body']}".lower()
            hits = [e for e in s["exclude"] if e.lower() in txt]
            if hits:
                bad.append({"id": r["id"], "url": r["url"], "why": ", ".join(hits)})
        out["should_exclude_kept"] = bad
        judged = [r for r in social if r["verdict"]]
        ok = [r for r in judged if r["verdict"] == "relevant" and not any(
            e.lower() in f"{r['title']} {r['body']}".lower() for e in s["exclude"])]
        out["precision"] = round(len(ok) / len(judged), 3) if judged else None
        tot_exp = sum(s["expected"].values())
        out["recall"] = round(min(1.0, len(social) / tot_exp), 3)
        out["missed"] = [{"url": f"({p}) {v['expected'] - v['found']} fewer than the tracker count",
                          "reason": "partial truth: tracker file not supplied, so misses are counts, not URLs"}
                         for p, v in per.items() if v["found"] < v["expected"]]
        if truth:  # real tracker supplied: URL-level recall
            out["partial_truth"] = False
            found, missed = 0, []
            for t in truth:
                k = _keys(t["url"])
                if k & set(by_hash):
                    found += 1
                else:
                    reason, _ = _diagnose(k, acc["id"])
                    missed.append({"url": t["url"], "platform": t["platform"], "reason": reason})
            out["recall"] = round(found / len(truth), 3) if truth else None
            out["missed"] = missed
    else:
        earned = [t for t in truth if not t["owned"]]
        owned = [t for t in truth if t["owned"]]
        found, missed, found_items = 0, [], []
        for t in earned:
            k = _keys(t["url"])
            hit = next((by_hash[h] for h in k if h in by_hash), None)
            if hit and hit["verdict"] != "irrelevant":
                found += 1
                found_items.append(hit)
            else:
                reason, iid = _diagnose(k, acc["id"])
                missed.append({"url": t["url"], "reason": reason, "item_id": iid, "note": t["note"]})
        out["recall"] = round(found / len(earned), 3) if earned else None
        out["found"], out["truth"] = found, len(earned)
        out["missed"] = missed
        # owned press release must be tagged owned and excluded from earned counts
        ow = []
        for t in owned:
            it = q1("SELECT id, owned_by FROM items WHERE url_hash = ANY(%s)", (list(_keys(t["url"])),))
            ow.append({"url": t["url"], "collected": bool(it), "tagged_owned": bool(it and it["owned_by"])})
        out["owned"] = ow
        out["owned_excluded"] = all(o["tagged_owned"] or not o["collected"] for o in ow)
        # tags on found earned items
        def has(it, fn):
            e = it["enrichment"] or {}
            try:
                return bool(fn(e))
            except Exception:
                return False
        n = len(found_items) or 1
        topics_txt = lambda e: " ".join(e.get("topics") or []).lower()  # noqa: E731
        out["tags"] = {
            "enriched": sum(1 for i in found_items if i["enrichment"]),
            "junior_cho": round(sum(has(i, lambda e: any("cho" in (sp.get("name") or "").lower()
                                                         for sp in e.get("spokespeople") or [])) for i in found_items) / n, 3),
            "topics": round(sum(has(i, lambda e: any(t in topics_txt(e) for t in
                                                     ("ready for every change", "mediasas", "travel", "critical illness")))
                                for i in found_items) / n, 3),
            "sentiment_ok": round(sum(1 for i in found_items if (i["sentiment"] or "neutral") != "negative") / n, 3),
            "independent_mediasas": sum(has(i, lambda e: "mediasas" in topics_txt(e) and
                                            (e.get("press_release") or {}).get("independent_commentary"))
                                        for i in found_items),
            "malay_summarised": sum(has(i, lambda e: e.get("summary_en")) for i in found_items
                                    if "rtm.gov.my" in i["url"] or "bharian" in i["url"] or "sinarharian" in i["url"]),
        }
        judged = [r for r in kept if r["verdict"] and not r["owned_by"]]
        truth_h = set().union(*[_keys(t["url"]) for t in earned]) if earned else set()
        on_topic = [r for r in judged if r["url_hash"] in truth_h or r["verdict"] == "relevant"]
        out["precision"] = round(len(on_topic) / len(judged), 3) if judged else None
        out["platforms"] = {"web": {"found": found, "expected": len(earned), "recall": out["recall"],
                                    "target": s["targets"]["recall"]}}
    out["collected"] = q1("""SELECT count(*) FILTER (WHERE status='done') AS done, count(*) FILTER (WHERE status='pending') AS pending,
                             count(*) FILTER (WHERE status='failed') AS failed FROM pending_urls WHERE tag=%s""",
                          (f"scen{key}",))
    out["apify_runs"] = q("""SELECT platform, status, items_found, items_new, cost_usd FROM apify_runs WHERE tag=%s
                             ORDER BY started_at""", (f"scen{key}",))
    if save:
        x("INSERT INTO scenario_runs (scenario, kind, score) VALUES (%s,'score',%s)",
          (key, Jsonb(_jsonable(out))))
    return out


def _jsonable(o):
    import json
    return json.loads(json.dumps(o, default=str))


def history(key):
    migrate()
    return q("""SELECT id, created_at, score->>'recall' AS recall, score->>'precision' AS precision
                FROM scenario_runs WHERE scenario=%s AND kind='score' ORDER BY id DESC LIMIT 10""", (key,))


def page():
    migrate()
    cards = []
    for k in ("B", "A"):
        try:
            sc = score(k)
        except Exception as e:  # never break the page
            sc = {"error": f"{type(e).__name__}: {e}"[:300]}
        started = q1("SELECT created_at FROM scenario_runs WHERE scenario=%s AND kind='start' ORDER BY id DESC LIMIT 1", (k,))
        cards.append({"key": k, "s": SCENARIOS[k], "sc": sc, "hist": history(k), "started": started})
    return render_template("scenarios.html", cards=cards)
