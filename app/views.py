from __future__ import annotations

import hmac
import json
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for

from . import ai, config, jobs, matching, spend
from .boolean.engine import parse
from .db import init_schema, q, q1, transaction, x

bp = Blueprint("main", __name__)

SENTIMENTS = ["positive", "neutral", "negative"]
PLATFORMS = ["web", "facebook", "instagram", "tiktok", "youtube"]


# ---------------------------------------------------------------- helpers


def account_or_404(slug):
    a = q1("SELECT * FROM accounts WHERE slug=%s", (slug,))
    if not a:
        abort(404)
    return a


def engagement_sql(alias="i"):
    return (f"(COALESCE(({alias}.metrics->>'likes')::bigint,0) + COALESCE(({alias}.metrics->>'comments')::bigint,0)"
            f" + COALESCE(({alias}.metrics->>'shares')::bigint,0) + COALESCE(({alias}.metrics->>'saves')::bigint,0))")


def account_stats(account_id):
    s = q1("""SELECT
                count(*) FILTER (WHERE v.verdict='relevant') AS relevant,
                count(*) FILTER (WHERE v.verdict='relevant' AND v.sentiment='positive') AS positive,
                count(*) FILTER (WHERE v.verdict='relevant' AND v.sentiment='neutral') AS neutral,
                count(*) FILTER (WHERE v.verdict='relevant' AND v.sentiment='negative') AS negative
              FROM ai_verdicts v JOIN items i ON i.id=v.item_id
              WHERE v.account_id=%s AND i.published_at >= now() - interval '7 days'
                AND EXISTS (SELECT 1 FROM matches m WHERE m.item_id=i.id AND m.account_id=v.account_id)""",
           (account_id,))
    s["triage"] = q1("""SELECT count(*) AS n FROM ai_verdicts v WHERE v.account_id=%s AND v.verdict='uncertain'
                        AND EXISTS (SELECT 1 FROM matches m WHERE m.item_id=v.item_id AND m.account_id=v.account_id)""",
                     (account_id,))["n"]
    s["pending"] = q1("""SELECT count(DISTINCT m.item_id) AS n FROM matches m
                         LEFT JOIN ai_verdicts v ON v.item_id=m.item_id AND v.account_id=m.account_id
                         WHERE m.account_id=%s AND v.item_id IS NULL""", (account_id,))["n"]
    return s


def feed_query(account_id, args, limit=40, offset=0):
    where = ["(v.verdict='relevant' OR v.verdict IS NULL)"]
    params = [account_id, account_id]
    if args.get("source_type") in ("news", "social"):
        where.append("i.source_type=%s")
        params.append(args["source_type"])
    if args.get("platform") in PLATFORMS:
        where.append("i.platform=%s")
        params.append(args["platform"])
    if args.get("sentiment") in SENTIMENTS:
        where.append("v.sentiment=%s")
        params.append(args["sentiment"])
    if args.get("language"):
        where.append("i.language=%s")
        params.append(args["language"])
    if args.get("outlet"):
        where.append("i.outlet_or_author=%s")
        params.append(args["outlet"])
    if args.get("day"):
        where.append("(i.published_at AT TIME ZONE 'Asia/Kuala_Lumpur')::date = %s")
        params.append(args["day"])
    if args.get("date_from"):
        where.append("(i.published_at AT TIME ZONE 'Asia/Kuala_Lumpur')::date >= %s")
        params.append(args["date_from"])
    if args.get("date_to"):
        where.append("(i.published_at AT TIME ZONE 'Asia/Kuala_Lumpur')::date <= %s")
        params.append(args["date_to"])
    if args.get("status") == "pending":
        where.append("v.verdict IS NULL")
    params += [limit, offset]
    return q(f"""SELECT i.*, v.verdict, v.sentiment, v.reason, v.topics, {engagement_sql()} AS engagement
                 FROM items i
                 LEFT JOIN ai_verdicts v ON v.item_id=i.id AND v.account_id=%s
                 WHERE EXISTS (SELECT 1 FROM matches m WHERE m.item_id=i.id AND m.account_id=%s)
                   AND {' AND '.join(where)}
                 ORDER BY i.published_at DESC NULLS LAST LIMIT %s OFFSET %s""", params)


def check_cron():
    if not config.CRON_SECRET:
        return True  # prototype: open until CRON_SECRET is set in Vercel
    auth = request.headers.get("Authorization", "")
    return hmac.compare_digest(auth.encode(), f"Bearer {config.CRON_SECRET}".encode())


@bp.app_template_filter("fmtnum")
def fmtnum(n):
    if n is None:
        return "–"
    n = int(n)
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 10_000:
        return f"{n / 1000:.0f}K"
    if n >= 1000:
        return f"{n / 1000:.1f}K"
    return str(n)


@bp.app_template_filter("ago")
def ago(dt):
    if not dt:
        return ""
    from datetime import timezone
    delta = datetime.now(timezone.utc) - dt
    if delta.days >= 2:
        return f"{delta.days}d ago"
    h = int(delta.total_seconds() // 3600)
    if h >= 1:
        return f"{h}h ago"
    return f"{max(1, int(delta.total_seconds() // 60))}m ago"


@bp.app_context_processor
def inject():
    try:
        accounts = q("SELECT id, name, slug FROM accounts ORDER BY id")
        triage_total = q1("""SELECT count(*) AS n FROM ai_verdicts v WHERE v.verdict='uncertain'
                     AND EXISTS (SELECT 1 FROM matches m WHERE m.item_id=v.item_id AND m.account_id=v.account_id)""")["n"]
        has_sample = bool(q1("SELECT 1 FROM items WHERE is_sample LIMIT 1"))
    except Exception:
        accounts, triage_total, has_sample = [], 0, False
    return {"nav_accounts": accounts, "triage_total": triage_total, "has_sample": has_sample}


# ---------------------------------------------------------------- pages


@bp.route("/healthz")
def healthz():
    return {"ok": True, "config": config.status()}


@bp.route("/")
def home():
    try:
        accounts = q("SELECT * FROM accounts ORDER BY id")
    except Exception as e:
        return render_template("setup.html", error=str(e), cfg=config.status())
    if not accounts:
        return render_template("setup.html", error=None, cfg=config.status())
    cards = [{"account": a, "stats": account_stats(a["id"])} for a in accounts]
    return render_template("home.html", cards=cards, spend=spend.summary())


@bp.route("/a/<slug>")
def dashboard(slug):
    a = account_or_404(slug)
    stats = account_stats(a["id"])
    brief = ai.latest_brief(a["id"])
    items = feed_query(a["id"], request.args)
    langs = [r["language"] for r in q("""SELECT DISTINCT i.language FROM items i JOIN matches m ON m.item_id=i.id
                                          WHERE m.account_id=%s AND i.language IS NOT NULL ORDER BY 1""", (a["id"],))]
    return render_template("dashboard.html", a=a, stats=stats, brief=brief, items=items, args=request.args,
                           langs=langs, platforms=PLATFORMS)


@bp.route("/a/<slug>/feed")
def feed(slug):
    a = account_or_404(slug)
    offset = int(request.args.get("offset", 0))
    items = feed_query(a["id"], request.args, offset=offset)
    return render_template("_feed.html", a=a, items=items, args=request.args, offset=offset)


@bp.route("/a/<slug>/charts.json")
def charts(slug):
    a = account_or_404(slug)
    days = 30
    start = date.today() - timedelta(days=days - 1)
    rows = q("""SELECT day, source_type, sum(n) AS n FROM daily_counts WHERE account_id=%s AND day >= %s
                GROUP BY 1,2""", (a["id"], start))
    labels = [(start + timedelta(days=i)).isoformat() for i in range(days)]
    series = {"news": [0] * days, "social": [0] * days}
    for r in rows:
        idx = (r["day"] - start).days
        if 0 <= idx < days:
            series[r["source_type"]][idx] = int(r["n"])
    sent = {r["sentiment"]: int(r["n"]) for r in q(
        "SELECT sentiment, sum(n) AS n FROM daily_counts WHERE account_id=%s AND day >= %s GROUP BY 1",
        (a["id"], start))}
    outlets = q("""SELECT i.outlet_or_author AS outlet, count(*) AS n FROM items i
                   JOIN ai_verdicts v ON v.item_id=i.id AND v.account_id=%s AND v.verdict='relevant'
                   WHERE i.published_at >= now() - interval '30 days' AND i.outlet_or_author IS NOT NULL
                     AND EXISTS (SELECT 1 FROM matches m WHERE m.item_id=i.id AND m.account_id=%s)
                   GROUP BY 1 ORDER BY 2 DESC LIMIT 10""", (a["id"], a["id"]))
    top_social = q(f"""SELECT i.id, i.platform, i.outlet_or_author, i.title, i.metrics, {engagement_sql()} AS engagement
                      FROM items i JOIN ai_verdicts v ON v.item_id=i.id AND v.account_id=%s AND v.verdict='relevant'
                      WHERE i.source_type='social' AND i.published_at >= now() - interval '30 days'
                        AND EXISTS (SELECT 1 FROM matches m WHERE m.item_id=i.id AND m.account_id=%s)
                      ORDER BY engagement DESC LIMIT 6""", (a["id"], a["id"]))
    return jsonify({
        "volume": {"labels": labels, "news": series["news"], "social": series["social"]},
        "sentiment": {s: sent.get(s, 0) for s in SENTIMENTS},
        "outlets": [{"outlet": r["outlet"], "n": r["n"]} for r in outlets],
        "top_social": [{**r, "url": url_for("main.item", item_id=r["id"])} for r in top_social],
    })


@bp.route("/a/<slug>/brief", methods=["POST"])
def regenerate_brief(slug):
    a = account_or_404(slug)
    try:
        _, msg = ai.generate_brief(a)
        if msg:
            flash(msg, "info")
        else:
            flash("AI brief regenerated.", "ok")
    except spend.SpendCapExceeded as e:
        flash(f"Spend cap reached: {e}", "error")
    except Exception as e:
        flash(f"Could not generate the brief: {e}", "error")
    return redirect(url_for("main.dashboard", slug=slug))


# ---------------------------------------------------------------- searches


@bp.route("/a/<slug>/searches")
def searches(slug):
    a = account_or_404(slug)
    rows = q("""SELECT s.*, (SELECT count(*) FROM matches m WHERE m.search_id=s.id) AS n_matches
                FROM searches s WHERE account_id=%s ORDER BY s.id""", (a["id"],))
    return render_template("searches.html", a=a, searches=rows)


@bp.route("/a/<slug>/searches/new", methods=["POST"])
def new_search(slug):
    a = account_or_404(slug)
    name = request.form.get("name") or "New search"
    category = request.form.get("category") or "company"
    text = request.form.get("query_text") or '"' + a["name"] + '"'
    with transaction():
        s = q1("""INSERT INTO searches (account_id, name, category, query_text, updated_by)
                  VALUES (%s,%s,%s,%s,'demo') RETURNING id""", (a["id"], name, category, text))
        x("INSERT INTO search_versions (search_id, version, query_text, created_by, note) VALUES (%s,1,%s,'demo','created')",
          (s["id"], text))
    matching.rerun_search(s["id"])
    jobs.refresh_daily_counts()
    return redirect(url_for("main.editor", search_id=s["id"]))


def _search_or_404(search_id):
    s = q1("""SELECT s.*, a.slug, a.name AS account_name FROM searches s JOIN accounts a ON a.id=s.account_id
              WHERE s.id=%s""", (search_id,))
    if not s:
        abort(404)
    return s


@bp.route("/searches/<int:search_id>")
def editor(search_id):
    s = _search_or_404(search_id)
    versions = q("SELECT * FROM search_versions WHERE search_id=%s ORDER BY version DESC", (search_id,))
    return render_template("editor.html", s=s, versions=versions)


def _preview(ids, limit=20):
    if not ids:
        return []
    return q("""SELECT id, title, outlet_or_author, platform, source_type, published_at, is_sample FROM items
                WHERE id = ANY(%s) ORDER BY published_at DESC NULLS LAST LIMIT %s""", (list(ids), limit))


@bp.route("/searches/<int:search_id>/check", methods=["POST"])
def check_search(search_id):
    """Live validation + match count + diff against the saved version. Never calls a paid API."""
    s = _search_or_404(search_id)
    text = (request.get_json(silent=True) or {}).get("query_text", "")
    res, hits = matching.evaluate(text, s["account_id"])
    saved = matching.current_matches(search_id)
    added, removed = hits - saved, saved - hits
    preview = _preview(hits)
    return jsonify({
        **res.to_dict(),
        "count": len(hits),
        "saved_count": len(saved),
        "added": len(added),
        "removed": len(removed),
        "added_preview": [_row(r) for r in _preview(added, 10)],
        "removed_preview": [_row(r) for r in _preview(removed, 10)],
        "preview": [_row(r) for r in preview],
    })


def _row(r):
    return {"id": r["id"], "title": r["title"], "outlet": r["outlet_or_author"], "platform": r["platform"],
            "date": r["published_at"].strftime("%d %b") if r["published_at"] else "", "sample": r["is_sample"],
            "url": url_for("main.item", item_id=r["id"])}


def _save_version(s, text, note, user="demo"):
    res = parse(text)
    if not res.ok:
        return None, res.error.to_dict()
    with transaction():
        cur = q1("SELECT version FROM searches WHERE id=%s FOR UPDATE", (s["id"],))
        v = cur["version"] + 1
        x("INSERT INTO search_versions (search_id, version, query_text, created_by, note) VALUES (%s,%s,%s,%s,%s)",
          (s["id"], v, text, user, note))
        x("UPDATE searches SET query_text=%s, version=%s, updated_at=now(), updated_by=%s WHERE id=%s",
          (text, v, user, s["id"]))
    added, removed = matching.rerun_search(s["id"])
    jobs.refresh_daily_counts()
    return {"version": v, "added": len(added), "removed": len(removed)}, None


@bp.route("/searches/<int:search_id>/save", methods=["POST"])
def save_search(search_id):
    s = _search_or_404(search_id)
    data = request.get_json(silent=True) or request.form
    text = data.get("query_text", "")
    if text == s["query_text"]:
        return jsonify({"ok": False, "error": {"message": "No changes to save", "position": 0}})
    result, err = _save_version(s, text, data.get("note") or None)
    if err:
        return jsonify({"ok": False, "error": err}), 400
    return jsonify({"ok": True, **result})


@bp.route("/searches/<int:search_id>/revert/<int:version>", methods=["POST"])
def revert_search(search_id, version):
    s = _search_or_404(search_id)
    old = q1("SELECT query_text FROM search_versions WHERE search_id=%s AND version=%s", (search_id, version))
    if not old:
        abort(404)
    if old["query_text"] == s["query_text"]:
        flash(f"Version {version} is already the current text.", "info")
    else:
        result, err = _save_version(s, old["query_text"], f"revert to v{version}")
        if err:
            flash(f"Could not revert: {err['message']}", "error")
        else:
            flash(f"Reverted to v{version} (saved as v{result['version']}): +{result['added']} added, "
                  f"−{result['removed']} removed.", "ok")
    return redirect(url_for("main.editor", search_id=search_id))


@bp.route("/searches/<int:search_id>/toggle", methods=["POST"])
def toggle_search(search_id):
    s = _search_or_404(search_id)
    x("UPDATE searches SET is_active = NOT is_active, updated_at=now() WHERE id=%s", (search_id,))
    matching.rerun_search(search_id)
    jobs.refresh_daily_counts()
    return redirect(url_for("main.searches", slug=s["slug"]))


@bp.route("/searches/<int:search_id>/version/<int:version>.txt")
def version_text(search_id, version):
    v = q1("SELECT query_text FROM search_versions WHERE search_id=%s AND version=%s", (search_id, version))
    if not v:
        abort(404)
    return v["query_text"], 200, {"Content-Type": "text/plain; charset=utf-8"}


# ---------------------------------------------------------------- triage


@bp.route("/triage")
def triage():
    slug = request.args.get("account")
    params = []
    extra = ""
    if slug:
        a = account_or_404(slug)
        extra = "AND v.account_id=%s"
        params.append(a["id"])
    rows = q(f"""SELECT i.*, v.account_id, v.reason, v.sentiment, v.topics, a.name AS account_name, a.slug
                 FROM ai_verdicts v JOIN items i ON i.id=v.item_id JOIN accounts a ON a.id=v.account_id
                 WHERE v.verdict='uncertain'
                   AND EXISTS (SELECT 1 FROM matches m WHERE m.item_id=v.item_id AND m.account_id=v.account_id)
                   {extra}
                 ORDER BY i.published_at DESC LIMIT 200""", params)
    recent = q("""SELECT t.*, a.name AS account_name FROM triage_decisions t JOIN accounts a ON a.id=t.account_id
                  ORDER BY t.created_at DESC LIMIT 10""")
    return render_template("triage.html", rows=rows, recent=recent, slug=slug)


@bp.route("/triage/<int:item_id>/<int:account_id>/<decision>", methods=["POST"])
def triage_decide(item_id, account_id, decision):
    if decision not in ("relevant", "irrelevant"):
        abort(400)
    ai.record_triage(item_id, account_id, decision)
    jobs.refresh_daily_counts()
    if request.headers.get("HX-Request") or request.is_json:
        return jsonify({"ok": True})
    return redirect(request.referrer or url_for("main.triage"))


# ---------------------------------------------------------------- item


@bp.route("/item/<int:item_id>")
def item(item_id):
    it = q1("SELECT * FROM items WHERE id=%s", (item_id,))
    if not it:
        abort(404)
    verdicts = q("""SELECT v.*, a.name AS account_name, a.slug FROM ai_verdicts v JOIN accounts a ON a.id=v.account_id
                    WHERE v.item_id=%s""", (item_id,))
    matched = q("""SELECT s.id, s.name, s.version, a.name AS account_name FROM matches m
                   JOIN searches s ON s.id=m.search_id JOIN accounts a ON a.id=m.account_id WHERE m.item_id=%s""",
                (item_id,))
    return render_template("item.html", it=it, verdicts=verdicts, matched=matched)


# ---------------------------------------------------------------- admin


@bp.route("/admin")
def admin():
    health = q("SELECT * FROM source_health ORDER BY source")
    runs = q("SELECT * FROM job_runs ORDER BY started_at DESC LIMIT 15")
    for r in runs:
        try:
            r["summary_obj"] = json.loads(r["summary"]) if r["summary"] else {}
        except ValueError:
            r["summary_obj"] = {}
    terms = q("""SELECT t.*, a.name AS account_name FROM collection_terms t JOIN accounts a ON a.id=t.account_id
                 ORDER BY t.platform, a.id, t.term_or_handle""")
    counts = q1("""SELECT (SELECT count(*) FROM items) AS items, (SELECT count(*) FROM items WHERE is_sample) AS sample,
                          (SELECT count(*) FROM matches) AS matches, (SELECT count(*) FROM ai_verdicts) AS verdicts,
                          (SELECT count(*) FROM rejected_fingerprints) AS rejected""")
    spend_log = q("SELECT * FROM spend_log ORDER BY created_at DESC LIMIT 15")
    return render_template("admin.html", spend=spend.summary(), health=health, runs=runs, terms=terms,
                           counts=counts, cfg=config.status(), spend_log=spend_log)


@bp.route("/admin/run/<job>", methods=["POST"])
def admin_run(job):
    fn = {"news": lambda: jobs.job_news(days=int(request.form.get("days", 1))),
          "backfill": lambda: jobs.job_news(days=7),
          "social": jobs.job_social, "filter": jobs.job_filter, "collect": jobs.job_collect,
          "counts": lambda: (jobs.refresh_daily_counts(), {"job": "counts", "ok": True})[1]}.get(job)
    if not fn:
        abort(404)
    result = fn()
    flash(f"{job}: {json.dumps({k: v for k, v in result.items() if k != 'job'}, default=str)[:400]}",
          "ok" if result.get("ok") else "error")
    return redirect(url_for("main.admin"))


TARGETED_DEFAULTS = {
    "account": "bmw",
    "search_name": "Test: UM rural electrification",
    "search_text": ('("Universiti Malaya" OR "University of Malaya" OR caseSensitive:(UM) OR UMPEDAC)\n'
                    'AND (BMW OR MINI)\n'
                    'AND (battery OR batteries OR "second-life" OR "second life" OR "2nd life" OR "2nd-life" OR rural\n'
                    '     OR electrification OR village* OR repurpos* OR "used EV")'),
    "domains": "carlist.my\npiston.my",
    "queries": 'BMW "Universiti Malaya"\nBMW UM second-life battery\nBMW rural electrification',
    "instagram": "https://www.instagram.com/carlistmy/\nhttps://www.instagram.com/piston.my/",
    "tiktok": "https://www.tiktok.com/@carlistmy",
    "windows": "2026-01-12..2026-01-25, 2026-08-05..2026-08-18",
    "posts_per_window": "30",
}


@bp.route("/admin/targeted", methods=["GET", "POST"])
def targeted():
    from . import targeted as tg
    if request.method == "GET":
        return render_template("targeted.html", f=TARGETED_DEFAULTS, result=None)
    f = request.form
    a = account_or_404(f["account"])
    # create or update the topic search for this account (versioned like any other search)
    text = f.get("search_text", "").strip()
    search_id = None
    if text:
        res = parse(text)
        if not res.ok:
            flash(f"Search has a syntax error: {res.error}", "error")
            return render_template("targeted.html", f=f, result=None)
        s = q1("SELECT * FROM searches WHERE account_id=%s AND name=%s", (a["id"], f["search_name"]))
        if not s:
            s = q1("""INSERT INTO searches (account_id, name, category, query_text, updated_by)
                      VALUES (%s,%s,'company',%s,'test') RETURNING *""", (a["id"], f["search_name"], text))
            x("INSERT INTO search_versions (search_id, version, query_text, created_by, note) VALUES (%s,1,%s,'test','targeted test')",
              (s["id"], text))
        elif s["query_text"] != text:
            _save_version({**s}, text, "targeted test", user="test")
        search_id = s["id"]
    lines = lambda k: [v.strip() for v in f.get(k, "").splitlines() if v.strip()]  # noqa: E731
    result = tg.run(domains=lines("domains"), queries=lines("queries"), instagram=lines("instagram"),
                    tiktok=lines("tiktok"), windows_text=f.get("windows", ""),
                    posts_per_window=max(1, min(100, int(f.get("posts_per_window") or 30))))
    if search_id:
        matching.rerun_search(search_id)
    jobs.refresh_daily_counts()
    result["search_id"] = search_id
    return render_template("targeted.html", f=f, result=result)


@bp.route("/admin/terms/<int:term_id>/confirm", methods=["POST"])
def confirm_term(term_id):
    x("UPDATE collection_terms SET confirmed = NOT confirmed WHERE id=%s", (term_id,))
    return redirect(url_for("main.admin") + "#terms")


@bp.route("/admin/terms", methods=["POST"])
def add_term():
    f = request.form
    x("""INSERT INTO collection_terms (account_id, platform, term_or_handle, type, confirmed)
         VALUES (%s,%s,%s,%s,TRUE) ON CONFLICT DO NOTHING""",
      (int(f["account_id"]), f["platform"], f["term_or_handle"].strip(), f["type"]))
    return redirect(url_for("main.admin") + "#terms")


@bp.route("/admin/init", methods=["POST"])
def admin_init():
    from .seed import seed
    init_schema()
    result = seed(with_samples=request.form.get("samples") == "1")
    flash(f"Database initialised: {result}", "ok")
    return redirect(url_for("main.home"))


@bp.route("/admin/clear-samples", methods=["POST"])
def clear_samples():
    from .seed import clear_samples as clear
    n = clear()
    flash(f"Removed {n} sample items.", "ok")
    return redirect(url_for("main.admin"))


# ---------------------------------------------------------------- cron


@bp.route("/api/cron/<job>", methods=["GET", "POST"])
def cron(job):
    if not check_cron():
        return jsonify({"error": "unauthorised"}), 401
    if job == "news":
        return jsonify(jobs.job_news(days=int(request.args.get("days", 1))))
    if job == "social":
        return jsonify(jobs.job_social())
    if job == "filter":
        return jsonify(jobs.job_filter())
    if job == "all":
        return jsonify(jobs.job_all())
    if job == "init":
        from .seed import seed
        init_schema()
        return jsonify(seed(with_samples=request.args.get("samples") == "1"))
    abort(404)
