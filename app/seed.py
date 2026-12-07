"""Seed accounts, collection terms, Company searches (byte-for-byte from CLAUDE.md) and optional SAMPLE data.
Idempotent: safe to run on every deploy."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import ai, jobs, matching
from .db import q, q1, x
from .ingest.common import Deduper, insert_item

SEED_DIR = Path(__file__).resolve().parent / "seed_data"

ACCOUNTS = [
    {
        "name": "BMW Group Malaysia", "slug": "bmw",
        "brief": ("BMW, MINI and BMW Motorrad in Malaysia: the local company, its leadership, models sold in Malaysia, "
                  "dealers, events, aftersales, recalls, EVs and charging, local motoring coverage."),
        "false_positives": ("Global BMW news with no Malaysian angle; used-car and rental listings; 'mini' as an "
                            "ordinary word; unrelated people with the same names as spokespeople."),
        "competitors": ["Mercedes-Benz", "Audi", "BYD", "Denza", "Volvo", "Tesla", "Zeekr"],
        "search_file": "bmw_company.bool",
        "news_terms": ["BMW", '"BMW Malaysia"', "MINI", "Motorrad", "宝马"],
        "social": [
            ("facebook", "https://www.facebook.com/BMWMalaysia"), ("instagram", "https://www.instagram.com/bmwmalaysia/"),
            ("tiktok", "https://www.tiktok.com/@bmwmalaysia"), ("facebook", "https://www.facebook.com/MINIMalaysia"),
            ("instagram", "https://www.instagram.com/minimalaysia/"),
            ("facebook", "https://www.facebook.com/BMWMotorradMalaysia"),
            ("instagram", "https://www.instagram.com/bmwmotorradmalaysia/"), ("youtube", "@BMWMalaysia"),
        ],
        "hashtags": ["#BMWMalaysia", "#MINIMalaysia"],
    },
    {
        "name": "Zurich Malaysia", "slug": "zurich",
        "brief": ("Zurich General Insurance Malaysia, Zurich Life Insurance Malaysia, Zurich General Takaful Malaysia, "
                  "Zurich Takaful Malaysia, their products, campaigns and spokespeople, and Malaysian insurance and "
                  "takaful industry news involving them."),
        "false_positives": ("The Swiss city; FC Zürich; Zurich Airport; the Zurich Classic golf event; global Zurich "
                            "Insurance Group news with no Malaysian angle."),
        "competitors": ["Allianz Malaysia", "AIA", "Great Eastern", "Prudential", "Etiqa", "Takaful Ikhlas",
                        "Tokio Marine"],
        "search_file": "zurich_company.bool",
        "news_terms": ["Zurich", '"Zurich Malaysia"', "takaful"],
        "social": [
            ("facebook", "https://www.facebook.com/ZurichMalaysia"), ("instagram", "https://www.instagram.com/zurichmalaysia/"),
            ("tiktok", "https://www.tiktok.com/@zurichmalaysia"), ("youtube", "@ZurichMalaysia"),
        ],
        "hashtags": ["#ZurichMalaysia"],
    },
]


def seed(with_samples=False):
    created = []
    for a in ACCOUNTS:
        row = q1("SELECT id FROM accounts WHERE slug=%s", (a["slug"],))
        if row:
            acct_id = row["id"]
        else:
            acct_id = q1("""INSERT INTO accounts (name, slug, relevance_brief, false_positives, competitors)
                            VALUES (%s,%s,%s,%s,%s) RETURNING id""",
                         (a["name"], a["slug"], a["brief"], a["false_positives"], a["competitors"]))["id"]
            created.append(a["slug"])
        for t in a["news_terms"]:
            x("""INSERT INTO collection_terms (account_id, platform, term_or_handle, type, confirmed)
                 VALUES (%s,'news',%s,'keyword',TRUE) ON CONFLICT DO NOTHING""", (acct_id, t))
        for platform, h in a["social"]:
            x("""INSERT INTO collection_terms (account_id, platform, term_or_handle, type, confirmed)
                 VALUES (%s,%s,%s,'account',FALSE) ON CONFLICT DO NOTHING""", (acct_id, platform, h))
        for tag in a["hashtags"]:
            for platform in ("instagram", "tiktok", "youtube"):
                x("""INSERT INTO collection_terms (account_id, platform, term_or_handle, type, confirmed)
                     VALUES (%s,%s,%s,'hashtag',TRUE) ON CONFLICT DO NOTHING""", (acct_id, platform, tag))
        if not q1("SELECT 1 FROM searches WHERE account_id=%s AND category='company'", (acct_id,)):
            text = (SEED_DIR / a["search_file"]).read_text(encoding="utf-8")
            sid = q1("""INSERT INTO searches (account_id, name, category, query_text, version, updated_by)
                        VALUES (%s,'Company','company',%s,1,'seed') RETURNING id""", (acct_id, text))["id"]
            x("""INSERT INTO search_versions (search_id, version, query_text, created_by, note)
                 VALUES (%s,1,%s,'seed','Original agency search, imported from Meltwater (typos kept)')""", (sid, text))
    result = {"accounts_created": created}
    if with_samples and not q1("SELECT 1 FROM items WHERE is_sample LIMIT 1"):
        result["samples"] = load_samples()
    matching.rematch_all()
    jobs.refresh_daily_counts()
    return result


def clear_samples():
    n = x("DELETE FROM items WHERE is_sample")
    x("DELETE FROM ai_briefs WHERE is_sample")
    x("DELETE FROM triage_decisions WHERE \"user\"='sample'")
    jobs.refresh_daily_counts()
    return n


def load_samples():
    from .seed_data.sample_data import BRIEFS, ITEMS, TRIAGE_EXAMPLES

    now = datetime.now(timezone.utc)
    accounts = {r["slug"]: r["id"] for r in q("SELECT id, slug FROM accounts")}
    dedupe = Deduper()
    ids = {}
    for it in ITEMS:
        url = f"https://sample.invalid/{it['key']}"
        iid = insert_item(source_type=it["source"], platform=it["platform"], url=url, title=it["title"],
                          body=it["body"], outlet=it["outlet"], language=it.get("lang", "en"),
                          published_at=now - timedelta(hours=it["hours_ago"]), metrics=it.get("metrics"),
                          malaysian=it.get("my", True), is_sample=True, check_title=False, deduper=dedupe)
        if iid:
            ids[it["key"]] = iid
    matching.match_items(list(ids.values()))
    stats = {"items": len(ids), "verdicts": 0, "rejected": 0}
    for it in ITEMS:
        iid = ids.get(it["key"])
        for slug, (verdict, sentiment, reason, topics) in (it.get("verdicts") or {}).items():
            acct = accounts[slug]
            if not iid or not q1("SELECT 1 FROM matches WHERE item_id=%s AND account_id=%s", (iid, acct)):
                continue  # only items the Boolean search actually matched get a verdict
            ai.apply_verdict(iid, acct, verdict, reason, sentiment, topics, "sample (pre-labelled)")
            stats["verdicts"] += 1
            stats["rejected"] += verdict == "irrelevant"
    for slug, body in BRIEFS.items():
        x("INSERT INTO ai_briefs (account_id, body, model, is_sample) VALUES (%s,%s,'sample',TRUE)",
          (accounts[slug], body))
    for slug, decision, title, outlet in TRIAGE_EXAMPLES:
        x("""INSERT INTO triage_decisions (account_id, decision, "user", title, outlet) VALUES (%s,%s,'sample',%s,%s)""",
          (accounts[slug], decision, title, outlet))
    return stats
