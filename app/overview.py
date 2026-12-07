"""Client overview data (spec 8.6): KPI row with deltas and sparklines, coverage by channel, top stories,
top social posts, top outlets, GEO snapshot. Owned items never count as earned coverage."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from .db import q, q1

MYT = timezone(timedelta(hours=8))
CHANNELS = [("web", "Articles"), ("instagram", "Instagram"), ("facebook", "Facebook"), ("tiktok", "TikTok"),
            ("youtube", "YouTube")]
COMPETITORS = {
    "bmw": ["Mercedes", "Audi", "Porsche", "BYD", "Denza", "Volvo", "Tesla", "Zeekr"],
    "zurich": ["Allianz", "Etiqa", "AIA", "Great Eastern", "Prudential", "Takaful Malaysia", "Tokio Marine",
               "Generali", "MSIG"],
}
EARNED = """v.verdict='relevant' AND i.owned_by IS DISTINCT FROM v.account_id
            AND EXISTS (SELECT 1 FROM matches m WHERE m.item_id=i.id AND m.account_id=v.account_id)"""


def _day(d):
    return d.astimezone(MYT).date()


def window(rng):
    now = datetime.now(timezone.utc)
    span = {"24h": timedelta(days=1), "7d": timedelta(days=7), "30d": timedelta(days=30),
            "90d": timedelta(days=90)}.get(rng, timedelta(days=7))
    return now - span, now, span


def kpis(acc, rng):
    a0, a1, span = window(rng)
    p0 = a0 - span

    def counts(s, e):
        return q1(f"""SELECT count(*) AS n, count(*) FILTER (WHERE v.sentiment='positive') AS pos,
                             count(*) FILTER (WHERE v.sentiment='negative') AS neg
                      FROM ai_verdicts v JOIN items i ON i.id=v.item_id
                      WHERE v.account_id=%s AND {EARNED} AND i.published_at >= %s AND i.published_at < %s""",
                  (acc["id"], s, e))

    cur, prev = counts(a0, a1), counts(p0, a0)
    comp = COMPETITORS.get(acc["slug"], [])
    rx = "(" + "|".join(comp) + ")" if comp else "(?!x)x"

    def comp_n(s, e):
        return q1("""SELECT count(*) AS n FROM items i WHERE i.published_at >= %s AND i.published_at < %s
                     AND i.outlet_id IS NOT NULL AND (i.title ~* %s OR i.body ~* %s)""", (s, e, rx, rx))["n"]

    cn, pn = comp_n(a0, a1), comp_n(p0, a0)
    sov = cur["n"] / (cur["n"] + cn) if (cur["n"] + cn) else None
    psov = prev["n"] / (prev["n"] + pn) if (prev["n"] + pn) else None
    net = round(100 * (cur["pos"] - cur["neg"]) / cur["n"]) if cur["n"] else None
    pnet = round(100 * (prev["pos"] - prev["neg"]) / prev["n"]) if prev["n"] else None
    # 30-day sparklines from the pre-computed daily table
    start = date.today() - timedelta(days=29)
    days = [start + timedelta(days=i) for i in range(30)]
    rows = q("""SELECT day, sentiment, sum(n) AS n FROM daily_counts WHERE account_id=%s AND day >= %s GROUP BY 1,2""",
             (acc["id"], start))
    tot = {d: 0 for d in days}
    netd = {d: [0, 0, 0] for d in days}
    for r in rows:
        if r["day"] in tot:
            tot[r["day"]] += int(r["n"])
            netd[r["day"]][{"positive": 0, "negative": 1}.get(r["sentiment"], 2)] += int(r["n"])
    spark_cov = [tot[d] for d in days]
    spark_net = [round(100 * (v[0] - v[1]) / sum(v)) if sum(v) else 0 for v in (netd[d] for d in days)]
    cd = {r["d"]: r["n"] for r in q("""SELECT (i.published_at AT TIME ZONE 'Asia/Kuala_Lumpur')::date AS d, count(*) AS n
                                        FROM items i WHERE i.published_at >= %s AND i.outlet_id IS NOT NULL
                                        AND (i.title ~* %s OR i.body ~* %s) GROUP BY 1""", (start, rx, rx))}
    spark_sov = [round(100 * tot[d] / (tot[d] + cd.get(d, 0))) if (tot[d] + cd.get(d, 0)) else 0 for d in days]
    geo = geo_snapshot(acc)
    return [
        {"label": "Earned coverage", "value": cur["n"], "fmt": "num", "delta": _delta(cur["n"], prev["n"], pct=True),
         "spark": spark_cov, "hint": "relevant items, owned excluded"},
        {"label": "Share of voice", "value": sov, "fmt": "pct", "delta": _delta(sov, psov), "spark": spark_sov,
         "hint": "vs competitor mentions in media-list outlets"},
        {"label": "Net sentiment", "value": net, "fmt": "signed", "delta": _delta(net, pnet, points=True),
         "spark": spark_net, "hint": "positive minus negative, % of items"},
        {"label": "AI visibility", "value": geo["visibility"] if geo else None, "fmt": "pct",
         "delta": None, "spark": None, "hint": (f"rank {geo['rank']}/{geo['of']} in GEO sample" if geo else "no GEO run yet")},
    ]


def _delta(cur, prev, pct=False, points=False):
    if cur is None or prev is None:
        return None
    if pct:
        if not prev:
            return {"text": "new" if cur else "0%", "dir": "up" if cur else "flat", "good": bool(cur)}
        ch = (cur - prev) / prev
        return {"text": f"{ch:+.0%}", "dir": "up" if ch > 0 else ("down" if ch < 0 else "flat"), "good": ch >= 0}
    ch = cur - prev
    txt = f"{ch:+.0f} pts" if points else f"{ch * 100:+.0f} pts"
    return {"text": txt, "dir": "up" if ch > 0 else ("down" if ch < 0 else "flat"), "good": ch >= 0}


def coverage(acc, rng):
    a0, a1, span = window(rng)
    days = max(7, min(90, span.days or 1))
    start = date.today() - timedelta(days=days - 1)
    labels = [start + timedelta(days=i) for i in range(days)]
    rows = q("""SELECT day, platform, sentiment, sum(n) AS n FROM daily_counts WHERE account_id=%s AND day >= %s
                GROUP BY 1,2,3""", (acc["id"], start))
    series = {c: [0] * days for c, _ in CHANNELS}
    pos, neg, tot = [0] * days, [0] * days, [0] * days
    for r in rows:
        i = (r["day"] - start).days
        if 0 <= i < days:
            ch = r["platform"] if r["platform"] in series else "web"
            series[ch][i] += int(r["n"])
            tot[i] += int(r["n"])
            if r["sentiment"] == "positive":
                pos[i] += int(r["n"])
            elif r["sentiment"] == "negative":
                neg[i] += int(r["n"])
    net = [round(100 * (p - n) / t) if t else None for p, n, t in zip(pos, neg, tot)]
    return {"labels": [d.isoformat() for d in labels], "series": [{"key": c, "label": l, "data": series[c]}
                                                                   for c, l in CHANNELS], "net": net}


def top_stories(acc, rng, limit=6):
    a0, a1, _ = window(rng)
    return q(f"""SELECT COALESCE(i.story_cluster_id, i.id) AS cid, count(*) AS pickups,
                        (array_agg(i.id ORDER BY i.published_at))[1] AS id,
                        (array_agg(i.title ORDER BY i.published_at))[1] AS title,
                        array_agg(DISTINCT i.outlet_or_author) AS outlets,
                        max(i.published_at) AS last_at,
                        (array_agg(v.sentiment ORDER BY i.published_at))[1] AS sentiment
                 FROM ai_verdicts v JOIN items i ON i.id=v.item_id
                 WHERE v.account_id=%s AND {EARNED} AND i.source_type='news' AND i.published_at >= %s
                 GROUP BY 1 ORDER BY pickups DESC, last_at DESC LIMIT %s""", (acc["id"], a0, limit))


def top_social(acc, rng, limit=6):
    a0, a1, _ = window(rng)
    return q(f"""SELECT i.id, i.platform, i.outlet_or_author, i.title, i.metrics, i.media_url, i.url,
                        COALESCE((i.metrics->>'views')::bigint,0) AS views,
                        (COALESCE((i.metrics->>'likes')::bigint,0) + COALESCE((i.metrics->>'comments')::bigint,0)
                         + COALESCE((i.metrics->>'shares')::bigint,0) + COALESCE((i.metrics->>'saves')::bigint,0)) AS engagement
                 FROM ai_verdicts v JOIN items i ON i.id=v.item_id
                 WHERE v.account_id=%s AND {EARNED} AND i.source_type IN ('social','story') AND i.published_at >= %s
                 ORDER BY engagement DESC, views DESC LIMIT %s""", (acc["id"], a0, limit))


TIER_REACH = {1: 500_000, 2: 100_000, 3: 20_000}


def top_outlets(acc, rng, limit=10):
    a0, a1, _ = window(rng)
    rows = q(f"""SELECT COALESCE(o.name, i.outlet_or_author) AS outlet, o.tier, o.id AS oid, count(*) AS n_items,
                        count(*) FILTER (WHERE v.sentiment='positive') AS pos,
                        count(*) FILTER (WHERE v.sentiment='neutral') AS neu,
                        count(*) FILTER (WHERE v.sentiment='negative') AS neg,
                        sum(COALESCE((i.metrics->>'views')::bigint,0)) AS views,
                        count(*) FILTER (WHERE i.source_type='news') AS articles
                 FROM ai_verdicts v JOIN items i ON i.id=v.item_id LEFT JOIN media_outlets o ON o.id=i.outlet_id
                 WHERE v.account_id=%s AND {EARNED} AND i.published_at >= %s
                 GROUP BY 1,2,3 ORDER BY n_items DESC LIMIT %s""", (acc["id"], a0, limit))
    for r in rows:
        r["reach"] = int(r["views"] or 0) + int(r["articles"] or 0) * TIER_REACH.get(r["tier"] or 3, 20_000)
    return rows


def geo_snapshot(acc):
    try:
        from . import geo
        m = geo.metrics(acc["slug"])
    except Exception:
        return None
    if not m or not m.get("run") or not m.get("brands"):
        return None
    c = m["client"]
    top = sorted(m["brands"], key=lambda r: -r["visibility"])[:5]
    return {"visibility": c["visibility"], "rank": c["visibility_rank"], "of": m["n_brands"], "top": top,
            "answers": len(m["answers"])}


def initials(name):
    parts = [p for p in (name or "?").replace("'", "").split() if p[:1].isalnum()]
    return ("".join(p[0] for p in parts[:2]) or "?").upper()
