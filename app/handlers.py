"""Job handlers. Each must finish well under 60 s and be idempotent (upsert by unique keys)."""
from __future__ import annotations

from .queue import handler


@handler("noop")
def noop(payload):
    return {"echo": payload}


@handler("fail_test")
def fail_test(payload):
    raise RuntimeError("deliberate failure to test retries")


# ------------------------------------------------------------------ articles (spec 5)
import time as _time  # noqa: E402

from .db import q as _q  # noqa: E402
from .queue import enqueue as _enqueue  # noqa: E402


@handler("discover_feeds", every=60, priority=4)
def discover_feeds(payload):
    """Fan out one job per active outlet that has a website or feed (each is a few seconds)."""
    bucket = int(_time.time() // 3600)
    n = 0
    for o in _q("""SELECT id FROM media_outlets WHERE active AND (cardinality(rss_urls) > 0 OR website IS NOT NULL)
                   ORDER BY tier, id"""):
        n += bool(_enqueue("feed_outlet", {"outlet_id": o["id"], "days": payload.get("days", 3)},
                           dedupe_key=f"feed:{o['id']}:{bucket}", priority=5))
    return {"queued_outlets": n}


@handler("feed_outlet")
def feed_outlet(payload):
    from .articles import feed_outlet as run
    return run(payload["outlet_id"], days=payload.get("days", 3))


@handler("discover_google_news", every=60, priority=4)
def discover_google_news(payload):
    from .articles import GOOGLE_EDITIONS
    bucket = int(_time.time() // 3600)
    terms = [r["term_or_handle"] for r in _q("SELECT DISTINCT term_or_handle FROM collection_terms WHERE platform='news'")]
    n = 0
    for t in terms:
        for ed in GOOGLE_EDITIONS:
            n += bool(_enqueue("google_news_term", {"term": t, "edition": ed[0], "days": payload.get("days", 2)},
                               dedupe_key=f"gn:{t}:{ed[0]}:{bucket}", priority=5))
    return {"queued_terms": n}


@handler("google_news_term")
def google_news_term(payload):
    from .articles import google_news
    return google_news(payload["term"], payload["edition"], days=payload.get("days", 2))


@handler("serper_search")
def serper_search(payload):
    from datetime import date as _date

    from .articles import serper
    df = _date.fromisoformat(payload["from"]) if payload.get("from") else None
    dt = _date.fromisoformat(payload["to"]) if payload.get("to") else None
    return serper(payload["q"], date_from=df, date_to=dt, tag=payload.get("tag"), num=payload.get("num", 20),
                  endpoint=payload.get("endpoint", "search"))


@handler("gdelt_search")
def gdelt_search(payload):
    from datetime import date as _date

    from .articles import gdelt
    return gdelt(payload["q"], _date.fromisoformat(payload["from"]), _date.fromisoformat(payload["to"]),
                 tag=payload.get("tag"))


@handler("fetch_pending", every=5, priority=3)
def fetch_pending(payload):
    from .articles import fetch_pending as run
    res = run(limit=payload.get("limit", 12), budget_s=40, tag=payload.get("tag"))
    if res.get("remaining") and res.get("fetched", 0) + res.get("failed", 0) > 0:
        # keep draining within this tick (or the next one) without waiting for the 5-minute schedule
        _enqueue("fetch_pending", {"tag": payload.get("tag")} if payload.get("tag") else {},
                 dedupe_key=f"fetchcont:{_time.time_ns()}", priority=6)
    return res


# ------------------------------------------------------------------ bootstrap (self-seeding on each deploy)
import os as _os  # noqa: E402


@handler("bootstrap", every=10, priority=0)
def bootstrap(payload):
    """Idempotent setup, run once per deployed commit: media list seed + xlsx import, v3 searches, tagging."""
    import json as _json
    from pathlib import Path

    from . import medialist as ml
    from .db import q1 as _q1, x as _x
    from .importer import import_xlsx
    sha = _os.environ.get("VERCEL_GIT_COMMIT_SHA", "local")
    done = _q1("SELECT v FROM kv WHERE k='bootstrap_sha'")
    if done and done["v"] == sha and not payload.get("force"):
        return {"skipped": "already bootstrapped", "sha": sha[:8]}
    out = {"sha": sha[:8], "seed": ml.seed()}
    out["xlsx"] = import_xlsx(str(Path(__file__).resolve().parents[1] / "data" / "media_list.xlsx"))
    try:
        from .seed_v3 import seed_v3
        out["v3"] = seed_v3()
    except ImportError:
        pass
    try:
        from .apify import seed_sources
        out["social_sources"] = seed_sources()
    except Exception as e:  # never block bootstrap
        out["social_sources_error"] = str(e)[:200]
    out["tagged"] = ml.tag_items()
    # Scenario runs are queued once per scenario version (dedupe key), B first then A (spec 12 task 7)
    _enqueue("scenario_run", {"key": "B"}, dedupe_key="scenario:B:v1", delay_s=60, priority=2)
    _enqueue("scenario_run", {"key": "A"}, dedupe_key="scenario:A:v1", delay_s=300, priority=2)
    # GEO sample run + website audits, once per version (spec 7)
    for slug in ("bmw", "zurich"):
        _enqueue("geo_run", {"slug": slug}, dedupe_key=f"geo:{slug}:v1", delay_s=120, priority=5)
        _enqueue("site_audit", {"slug": slug}, dedupe_key=f"audit:{slug}:v1", priority=5)
    _x("""INSERT INTO kv (k, v) VALUES ('bootstrap_sha', %s) ON CONFLICT (k) DO UPDATE SET v=EXCLUDED.v, updated_at=now()""",
       (_json.dumps(sha),))
    return out


# ------------------------------------------------------------------ relevance (spec 3.4)


@handler("ai_filter", every=10, priority=4)
def ai_filter(payload):
    from . import ai
    res = {"filter": ai.run_filter(time_budget=25)}
    res["enrich"] = ai.run_enrichment(time_budget=20)
    if (res["enrich"].get("remaining") or 0) > 0 and res["enrich"].get("enriched"):
        _enqueue("ai_filter", {}, dedupe_key=f"aicont:{_time.time_ns()}", priority=6)
    return res


@handler("rollup", every=15, priority=6)
def rollup(payload):
    from .jobs import refresh_daily_counts, purge
    refresh_daily_counts()
    purge()
    return {"ok": True}


# ------------------------------------------------------------------ social (spec 6)


@handler("ingest_social_run", priority=2)
def ingest_social_run(payload):
    from .apify import ingest_run
    return ingest_run(payload["run_id"])


@handler("apify_poll", every=5, priority=3)
def apify_poll(payload):
    from .apify import poll_runs
    return poll_runs()


@handler("social_collect", every=360, priority=5)
def social_collect(payload):
    """Recurring account-based collection: last 3 days. TEST_MODE limits it to the six verified core outlets."""
    from datetime import date, timedelta

    from . import config
    from .apify import CORE_OUTLETS, collect_window, configured
    if not configured():
        return {"skipped": "APIFY_TOKEN not set"}
    outlets = payload.get("outlets") or (CORE_OUTLETS if config.TEST_MODE else None)
    df = date.fromisoformat(payload["from"]) if payload.get("from") else date.today() - timedelta(days=3)
    dt = date.fromisoformat(payload["to"]) if payload.get("to") else None
    return collect_window(df, dt, outlets, tuple(payload.get("platforms") or ("instagram", "tiktok", "facebook")),
                          limit=payload.get("limit", 10 if config.TEST_MODE else 30), tag=payload.get("tag"))


@handler("youtube_collect", every=120, priority=5)
def youtube_collect(payload):
    from datetime import date, timedelta

    from . import config
    from .apify import CORE_OUTLETS, youtube_window
    outlets = payload.get("outlets") or (CORE_OUTLETS if config.TEST_MODE else None)
    df = date.fromisoformat(payload["from"]) if payload.get("from") else date.today() - timedelta(days=3)
    dt = date.fromisoformat(payload["to"]) if payload.get("to") else None
    return youtube_window(df, dt, outlets)


@handler("social_keyword_discovery", every=720, priority=7)
def social_keyword_discovery(payload):
    """Keyword discovery beyond the media list (spec 6.2): TikTok search + Instagram hashtags. Small limits."""
    from datetime import date, timedelta

    from . import spend
    from .apify import configured, start_run
    if not configured():
        return {"skipped": "APIFY_TOKEN not set"}
    out = {}
    df = date.today() - timedelta(days=3)
    try:
        out["tiktok"] = start_run("tiktok", "keyword", (), df, None, 10, "discovery",
                                  queries=payload.get("tiktok", ["BMW Malaysia", "Zurich Malaysia"]))
        out["instagram"] = start_run("instagram", "keyword", (), df, None, 10, "discovery",
                                     queries=payload.get("instagram", ["BMWMalaysia", "ZurichMalaysia"]))
    except spend.SpendCapExceeded as e:
        out["stopped"] = str(e)
    return out


# ------------------------------------------------------------------ test scenarios (spec 10)


@handler("scenario_run", priority=2)
def scenario_run(payload):
    from .scenarios import start
    return start(payload["key"])


@handler("scenario_score", priority=6)
def scenario_score(payload):
    from .scenarios import score
    sc = score(payload["key"], save=True)
    return {"recall": sc.get("recall"), "precision": sc.get("precision"), "kept": sc.get("kept")}


# ------------------------------------------------------------------ GEO (spec 7)


@handler("geo_run", priority=5)
def geo_run(payload):
    from .geo import start_run
    return start_run(payload["slug"], payload.get("label", "sample"))


@handler("geo_ask", priority=5)
def geo_ask(payload):
    from .geo import ask_job
    return ask_job(payload["run_id"], payload["prompt_id"], payload["engine"])


@handler("geo_analyse", priority=5)
def geo_analyse(payload):
    from .geo import analyse
    return analyse(payload["answer_id"])


@handler("site_audit", priority=6)
def site_audit(payload):
    from .geo import audit_site
    return audit_site(payload["slug"])


# ------------------------------------------------------------------ stories (spec 6.3)


@handler("capture_stories", every=360, priority=5)
def capture_stories(payload):
    from .stories import capture
    return capture(payload.get("outlets"))


@handler("story_purge", every=360, priority=8)
def story_purge(payload):
    from .stories import purge
    return purge()
