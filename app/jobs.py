"""Background jobs, triggered by Vercel Cron (vercel.json), the GitHub Actions scheduler, or the admin page."""
from __future__ import annotations

import json
import logging
import time

from . import ai, matching
from .db import q1, x
from .ingest import news, social

log = logging.getLogger(__name__)


def _run(job, fn):
    row = q1("INSERT INTO job_runs (job) VALUES (%s) RETURNING id", (job,))
    t0 = time.time()
    try:
        summary = fn()
        ok = True
    except Exception as e:  # record and surface on the admin page
        log.exception("job %s failed", job)
        summary, ok = {"error": str(e)[:500]}, False
    summary["seconds"] = round(time.time() - t0, 1)
    x("UPDATE job_runs SET finished_at=now(), ok=%s, summary=%s WHERE id=%s",
      (ok, json.dumps(summary, default=str), row["id"]))
    return {"job": job, "ok": ok, **summary}


def refresh_daily_counts():
    """Pre-compute per-account daily counts for fast dashboards (last 60 days)."""
    x("DELETE FROM daily_counts WHERE day >= (now() - interval '60 days')::date")
    x("""INSERT INTO daily_counts (account_id, day, source_type, platform, sentiment, n)
         SELECT v.account_id, (i.published_at AT TIME ZONE 'Asia/Kuala_Lumpur')::date, i.source_type, i.platform,
                COALESCE(v.sentiment,'neutral'), count(*)
         FROM ai_verdicts v JOIN items i ON i.id=v.item_id
         WHERE v.verdict='relevant' AND i.published_at >= now() - interval '60 days'
           AND i.owned_by IS DISTINCT FROM v.account_id
           AND EXISTS (SELECT 1 FROM matches m WHERE m.item_id=i.id AND m.account_id=v.account_id)
         GROUP BY 1,2,3,4,5""")


def purge():
    x("DELETE FROM rejected_fingerprints WHERE created_at < now() - interval '30 days'")


def job_news(days=1):
    """v3: news collection goes through the job queue (outlet feeds + Google News with resolved links)."""
    def fn():
        import time as _t

        from . import handlers  # noqa: F401
        from .queue import enqueue, tick
        b = int(_t.time())
        enqueue("discover_feeds", {"days": max(days, 1)}, dedupe_key=f"manual:feeds:{b}", priority=1)
        enqueue("discover_google_news", {"days": max(days, 1)}, dedupe_key=f"manual:gn:{b}", priority=1)
        return tick(budget_s=45, source="admin-news")
    return _run(f"news ({days}d)", fn)


def job_social():
    def fn():
        trig = social.trigger_snapshots()
        ids, snap = social.collect_snapshots()
        yids, yt = social.collect_youtube()
        new_matches = matching.match_items(ids + yids)
        refresh_daily_counts()
        return {"brightdata_trigger": trig, "brightdata_collect": snap, "youtube": yt, "new_matches": new_matches}
    return _run("social", fn)


def job_collect():
    """Download finished Bright Data snapshots only (no new triggers, no YouTube)."""
    def fn():
        ids, snap = social.collect_snapshots()
        new_matches = matching.match_items(ids)
        refresh_daily_counts()
        return {"brightdata_collect": snap, "new_items": len(ids), "new_matches": new_matches}
    return _run("collect snapshots", fn)


def job_filter():
    def fn():
        stats = ai.run_filter()
        refresh_daily_counts()
        purge()
        return stats
    return _run("ai filter", fn)


def job_all(days=1):
    return [job_news(days), job_social(), job_filter()]
