"""Machine endpoints: /api/jobs/tick (cron-job.org every 5 min) and /api/webhooks/* (Apify). CRON_SECRET protected."""
from __future__ import annotations

import hmac
import logging

from flask import Blueprint, jsonify, request

from . import config

api = Blueprint("api", __name__)
log = logging.getLogger(__name__)


def secret_ok():
    if not config.CRON_SECRET:
        return True  # prototype: open until CRON_SECRET is set
    want = config.CRON_SECRET.encode()
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer ") and hmac.compare_digest(auth[7:].strip().encode(), want):
        return True
    s = request.args.get("secret", "")
    return bool(s) and hmac.compare_digest(s.encode(), want)


@api.route("/api/jobs/tick", methods=["GET", "POST"])
def tick():
    if not secret_ok():
        return jsonify({"ok": False, "error": "unauthorised"}), 401
    try:
        from .queue import tick as run_tick
        budget = min(50, float(request.args.get("budget", 50)))
        return jsonify(run_tick(budget_s=budget, source=request.args.get("source", "cron")))
    except Exception as e:
        # Always 200 for an authorised call so cron-job.org never disables the job; the error is logged and returned.
        log.exception("tick failed")
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {e}"[:500]}), 200


@api.route("/api/webhooks/apify", methods=["POST", "GET"])
def apify_webhook():
    if not secret_ok():
        return jsonify({"ok": False, "error": "unauthorised"}), 401
    try:
        from .queue import enqueue, migrate
        migrate()
        body = request.get_json(silent=True) or {}
        run = (body.get("resource") or {})
        run_id = run.get("id") or body.get("runId") or request.args.get("runId")
        if run_id:
            enqueue("ingest_social_run", {"run_id": run_id, "event": body.get("eventType")},
                    dedupe_key=f"ingest:{run_id}", priority=2)
        return jsonify({"ok": True, "run_id": run_id})
    except Exception as e:
        log.exception("webhook failed")
        return jsonify({"ok": False, "error": str(e)[:300]}), 200


@api.route("/api/status")
def status():
    """Aggregate-only status JSON (no secrets, no item text) for checking the unattended run."""
    import json as _json

    from . import config, spend
    from .db import q, q1
    from .queue import migrate
    migrate()
    out = {"cfg": config.status(), "spend": spend.summary()}
    out["counts"] = q1("""SELECT (SELECT count(*) FROM items) AS items,
        (SELECT count(*) FROM items WHERE source_type='news') AS articles,
        (SELECT count(*) FROM items WHERE source_type='social') AS social,
        (SELECT count(*) FROM items WHERE source_type='story') AS stories,
        (SELECT count(*) FROM items WHERE url LIKE '%%news.google.com%%') AS gn_urls,
        (SELECT count(*) FROM media_outlets) AS outlets, (SELECT count(*) FROM outlet_handles WHERE verified) AS verified_handles,
        (SELECT count(*) FROM matches) AS matches, (SELECT count(*) FROM ai_verdicts) AS verdicts,
        (SELECT count(*) FROM ai_verdicts WHERE enrichment IS NOT NULL) AS enriched,
        (SELECT count(*) FROM pending_urls WHERE status='pending') AS pending_urls""")
    out["extraction"] = q("""SELECT extraction_method AS m, count(*) AS n FROM items WHERE source_type='news'
                             AND fetched_at > now() - interval '2 days' GROUP BY 1""")
    out["jobs"] = q("SELECT type, status, count(*) AS n FROM jobs GROUP BY 1,2 ORDER BY 1,2")
    out["errors"] = q("""SELECT type, attempts, left(last_error, 300) AS err, updated_at FROM jobs
                         WHERE last_error IS NOT NULL ORDER BY updated_at DESC LIMIT 15""")
    out["ticks"] = q("SELECT started_at, source, jobs_run, seconds FROM ticks ORDER BY id DESC LIMIT 5")
    return jsonify(_json.loads(_json.dumps(out, default=str)))
