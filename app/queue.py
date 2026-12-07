"""Postgres job queue (spec 3.1). tick() claims jobs with FOR UPDATE SKIP LOCKED and runs them until the time
budget is used. Retries: 3 attempts with 1, 5, 15 minute backoff. Jobs stuck 'running' > 5 min are re-queued.
Recurring work is enqueued by tick() itself with a time-bucket dedupe key, so cron-job.org only has to call tick."""
from __future__ import annotations

import json
import logging
import time
import traceback
from pathlib import Path

from .db import get_conn, q, q1, x

log = logging.getLogger(__name__)
HANDLERS: dict = {}
BACKOFF_MIN = [1, 5, 15]
MAX_ATTEMPTS = 3
# type -> (interval minutes, payload, priority). Filled by modules that register recurring jobs.
SCHEDULE: dict = {}
_migrated = False


def handler(name, every=None, payload=None, priority=5):
    def deco(fn):
        HANDLERS[name] = fn
        if every:
            SCHEDULE[name] = (every, payload or {}, priority)
        return fn
    return deco


def migrate():
    global _migrated
    if _migrated:
        return
    sql = (Path(__file__).parent / "schema_v3.sql").read_text()
    with get_conn().cursor() as cur:
        cur.execute(sql)
    _migrated = True


def enqueue(type_, payload=None, dedupe_key=None, delay_s=0, priority=5):
    row = q1("""INSERT INTO jobs (type, payload, dedupe_key, run_after, priority)
                VALUES (%s, %s, %s, now() + make_interval(secs => %s), %s)
                ON CONFLICT (dedupe_key) DO NOTHING RETURNING id""",
             (type_, json.dumps(payload or {}, default=str), dedupe_key, delay_s, priority))
    return row["id"] if row else None


def _schedule_recurring():
    now = int(time.time())
    for name, (every, payload, prio) in SCHEDULE.items():
        bucket = now // (every * 60)
        enqueue(name, payload, dedupe_key=f"sched:{name}:{bucket}", priority=prio)


def _claim():
    return q1("""UPDATE jobs SET status='running', locked_at=now(), attempts=attempts+1, updated_at=now()
                 WHERE id = (SELECT id FROM jobs WHERE status='queued' AND run_after <= now()
                             ORDER BY priority, run_after, id FOR UPDATE SKIP LOCKED LIMIT 1)
                 RETURNING *""")


def run_job(job):
    fn = HANDLERS.get(job["type"])
    try:
        if not fn:
            raise RuntimeError(f"no handler for job type {job['type']}")
        result = fn(job["payload"] or {}) or {}
        x("UPDATE jobs SET status='done', result=%s, last_error=NULL, updated_at=now() WHERE id=%s",
          (json.dumps(result, default=str)[:20000], job["id"]))
        return True
    except Exception as e:  # each job is isolated; failures are retried with backoff
        err = f"{type(e).__name__}: {e}"[:1000]
        log.warning("job %s %s failed: %s", job["id"], job["type"], traceback.format_exc()[-800:])
        if job["attempts"] >= MAX_ATTEMPTS:
            x("UPDATE jobs SET status='failed', last_error=%s, updated_at=now() WHERE id=%s", (err, job["id"]))
        else:
            mins = BACKOFF_MIN[min(job["attempts"], len(BACKOFF_MIN)) - 1]
            x("""UPDATE jobs SET status='queued', last_error=%s, run_after=now() + make_interval(mins => %s),
                 updated_at=now() WHERE id=%s""", (err, mins, job["id"]))
        return False


def tick(budget_s=50, source="cron", schedule=True):
    t0 = time.time()
    migrate()
    from . import handlers  # noqa: F401  registers HANDLERS / SCHEDULE
    x("UPDATE jobs SET status='queued', locked_at=NULL WHERE status='running' AND locked_at < now() - interval '5 minutes'")
    if schedule:
        _schedule_recurring()
    ran, ok = 0, 0
    while time.time() - t0 < budget_s:
        job = _claim()
        if not job:
            break
        ran += 1
        ok += run_job(job)
    secs = round(time.time() - t0, 1)
    x("INSERT INTO ticks (source, jobs_run, seconds) VALUES (%s,%s,%s)", (source, ran, secs))
    return {"ok": True, "jobs_run": ran, "jobs_ok": ok, "seconds": secs,
            "queued": q1("SELECT count(*) AS n FROM jobs WHERE status='queued'")["n"]}


def stats():
    return {
        "by_status": q("SELECT type, status, count(*) AS n FROM jobs GROUP BY 1,2 ORDER BY 1,2"),
        "recent": q("SELECT id, type, status, attempts, last_error, updated_at FROM jobs ORDER BY updated_at DESC LIMIT 30"),
        "ticks": q("SELECT * FROM ticks ORDER BY id DESC LIMIT 10"),
    }
