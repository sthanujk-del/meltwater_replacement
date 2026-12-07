"""Stage 2 relevance filter (Claude Haiku) and the weekly AI brief (Claude Sonnet).
Every call goes through the spend guard."""
from __future__ import annotations

import json
import logging
import time

from . import config, spend
from .db import q, q1, transaction, x

log = logging.getLogger(__name__)

BATCH_SIZE = 20
EXCERPT_CHARS = 1200

VERDICT_SCHEMA = {
    "type": "object",
    "properties": {
        "results": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "verdict": {"type": "string", "enum": ["relevant", "irrelevant", "uncertain"]},
                    "reason": {"type": "string"},
                    "sentiment": {"type": "string", "enum": ["positive", "neutral", "negative"]},
                    "topics": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["id", "verdict", "reason", "sentiment", "topics"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["results"],
    "additionalProperties": False,
}


def _client():
    import anthropic

    if not config.ANTHROPIC_API_KEY:
        raise RuntimeError("ANTHROPIC_API_KEY is not set")
    return anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)


def system_prompt(account) -> str:
    """Stable per account (no timestamps), so it caches across batches."""
    return (
        "You are the relevance filter for a media-monitoring service run by a Malaysian PR agency.\n"
        f"Client: {account['name']}\n\n"
        f"What counts as relevant coverage for this client:\n{account['relevance_brief']}\n\n"
        f"Known false positives (mark these irrelevant):\n{account['false_positives'] or '(none listed)'}\n\n"
        "For each item you receive, decide:\n"
        "- verdict: 'relevant' if it is clearly about the client in the sense above; 'irrelevant' if it clearly is not; "
        "'uncertain' if a human should check (ambiguous names, thin text, borderline angle).\n"
        "- reason: one short line a PR executive can read at a glance.\n"
        "- sentiment: towards the client brand (not the tone of the article overall). Use 'neutral' when the item "
        "is not about the client or does not express a view.\n"
        "- topics: 1 to 4 short lowercase topic tags (e.g. 'launch', 'ev', 'recall', 'claims', 'csr').\n"
        "Return one result per input item, using the item's id."
    )


def triage_examples(account_id, limit=10):
    rows = q("""SELECT decision, title, outlet, snippet FROM triage_decisions WHERE account_id=%s
                ORDER BY created_at DESC LIMIT %s""", (account_id, limit))
    if not rows:
        return ""
    lines = ["Recent decisions by the agency team (follow these precedents):"]
    for r in rows:
        lines.append(f"- {r['decision'].upper()}: \"{r['title']}\" ({r['outlet'] or 'unknown outlet'})")
    return "\n".join(lines)


def _item_block(r):
    body = (r["body"] or "").strip().replace("\n", " ")[:EXCERPT_CHARS]
    return json.dumps({
        "id": r["id"], "title": r["title"], "outlet_or_author": r["outlet_or_author"],
        "platform": r["platform"], "language": r["language"], "excerpt": body,
    }, ensure_ascii=False)


def pending_matches(limit=400):
    """(item, account) pairs that matched a search but have no verdict yet."""
    return q("""SELECT DISTINCT i.id, m.account_id, i.title, i.body, i.outlet_or_author, i.platform, i.language
                FROM matches m JOIN items i ON i.id = m.item_id
                LEFT JOIN ai_verdicts v ON v.item_id = m.item_id AND v.account_id = m.account_id
                WHERE v.item_id IS NULL
                ORDER BY i.id DESC LIMIT %s""", (limit,))


def classify_batch(account, rows):
    est = len(rows) * 0.0005 + 0.002  # generous upper bound for a Haiku batch
    spend.guard("anthropic", est)
    client = _client()
    examples = triage_examples(account["id"])
    user = ((examples + "\n\n") if examples else "") + "Items:\n" + "\n".join(_item_block(r) for r in rows)
    resp = client.messages.create(
        model=config.FILTER_MODEL,
        max_tokens=4000,
        system=[{"type": "text", "text": system_prompt(account), "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": user}],
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": VERDICT_SCHEMA}},
    )
    cost = spend.anthropic_cost(config.FILTER_MODEL, resp.usage)
    spend.record("anthropic", 1, cost, f"filter {account['slug']} x{len(rows)}")
    if resp.stop_reason not in ("end_turn", "stop_sequence"):
        raise RuntimeError(f"filter stopped: {resp.stop_reason}")
    text = next(b.text for b in resp.content if b.type == "text")
    return json.loads(text)["results"]


def apply_verdict(item_id, account_id, verdict, reason, sentiment, topics, model, source="ai"):
    """Store a verdict. 'irrelevant' deletes the match + verdict, fingerprints the URL for this account and
    deletes the item when no other account still matches it."""
    with transaction():
        if verdict == "irrelevant":
            item = q1("SELECT url_hash FROM items WHERE id=%s", (item_id,))
            if not item:
                return
            x("""INSERT INTO rejected_fingerprints (url_hash, account_id, reason) VALUES (%s,%s,%s)
                 ON CONFLICT (url_hash, account_id) DO UPDATE SET reason=EXCLUDED.reason, created_at=now()""",
              (item["url_hash"], account_id, f"{source}: {reason}"[:500]))
            x("DELETE FROM matches WHERE item_id=%s AND account_id=%s", (item_id, account_id))
            x("DELETE FROM ai_verdicts WHERE item_id=%s AND account_id=%s", (item_id, account_id))
            others = q1("SELECT 1 FROM matches WHERE item_id=%s LIMIT 1", (item_id,))
            if not others:
                x("DELETE FROM items WHERE id=%s", (item_id,))
        else:
            x("""INSERT INTO ai_verdicts (item_id, account_id, verdict, reason, sentiment, topics, model)
                 VALUES (%s,%s,%s,%s,%s,%s,%s)
                 ON CONFLICT (item_id, account_id) DO UPDATE SET verdict=EXCLUDED.verdict, reason=EXCLUDED.reason,
                   sentiment=EXCLUDED.sentiment, topics=EXCLUDED.topics, model=EXCLUDED.model, created_at=now()""",
              (item_id, account_id, verdict, reason, sentiment, topics, model))


def run_filter(time_budget=None):
    """Classify pending matches in batches until done, capped, or out of time."""
    time_budget = time_budget or config.JOB_TIME_BUDGET
    start = time.time()
    stats = {"classified": 0, "relevant": 0, "irrelevant": 0, "uncertain": 0, "errors": 0}
    if not config.ANTHROPIC_API_KEY:
        stats["skipped"] = "ANTHROPIC_API_KEY not set"
        return stats
    accounts = {a["id"]: a for a in q("SELECT * FROM accounts")}
    pending = pending_matches()
    by_acct: dict[int, list] = {}
    for r in pending:
        by_acct.setdefault(r["account_id"], []).append(r)
    for acct_id, rows in by_acct.items():
        for i in range(0, len(rows), BATCH_SIZE):
            if time.time() - start > time_budget:
                stats["stopped"] = "time budget"
                return stats
            batch = rows[i:i + BATCH_SIZE]
            try:
                results = classify_batch(accounts[acct_id], batch)
            except spend.SpendCapExceeded as e:
                stats["stopped"] = str(e)
                return stats
            except Exception as e:  # keep going with the next batch
                log.exception("filter batch failed")
                stats["errors"] += 1
                stats["last_error"] = str(e)[:300]
                continue
            ids = {r["id"] for r in batch}
            for res in results:
                if res["id"] not in ids:
                    continue
                apply_verdict(res["id"], acct_id, res["verdict"], res["reason"][:400], res["sentiment"],
                              [t[:40] for t in res["topics"][:4]], config.FILTER_MODEL)
                stats["classified"] += 1
                stats[res["verdict"]] += 1
    return stats


def record_triage(item_id, account_id, decision, user="demo"):
    item = q1("SELECT title, outlet_or_author, body FROM items WHERE id=%s", (item_id,))
    if not item:
        return
    x("""INSERT INTO triage_decisions (item_id, account_id, decision, "user", title, outlet, snippet)
         VALUES (%s,%s,%s,%s,%s,%s,%s)""",
      (item_id, account_id, decision, user, item["title"], item["outlet_or_author"], (item["body"] or "")[:300]))
    v = q1("SELECT sentiment, topics FROM ai_verdicts WHERE item_id=%s AND account_id=%s", (item_id, account_id))
    apply_verdict(item_id, account_id, decision, f"Confirmed {decision} in triage by {user}",
                  (v or {}).get("sentiment") or "neutral", (v or {}).get("topics") or [], "human", source="triage")


# ---------------------------------------------------------------- brief


def generate_brief(account):
    rows = q("""SELECT i.title, i.outlet_or_author, i.platform, i.source_type, i.published_at::date AS d,
                       v.sentiment, v.topics, i.metrics
                FROM items i JOIN ai_verdicts v ON v.item_id=i.id AND v.account_id=%s AND v.verdict='relevant'
                WHERE i.published_at >= now() - interval '7 days'
                  AND EXISTS (SELECT 1 FROM matches m WHERE m.item_id=i.id AND m.account_id=%s)
                ORDER BY i.published_at DESC LIMIT 150""", (account["id"], account["id"]))
    if not rows:
        return None, "No relevant coverage in the last 7 days to summarise."
    spend.guard("anthropic", 0.15)
    lines = [f"{r['d']} | {r['source_type']}/{r['platform']} | {r['outlet_or_author']} | {r['sentiment']} | "
             f"{', '.join(r['topics'] or [])} | {r['title']}" for r in rows]
    prompt = (
        f"Coverage for {account['name']} over the last 7 days, one item per line "
        "(date | source | outlet | sentiment towards the client | topics | headline):\n\n" + "\n".join(lines) +
        "\n\nWrite exactly five bullet points for the agency's account team: the main stories, the sentiment "
        "picture, notable outlets or social posts, any risk to watch, and one recommended action. "
        "Each bullet is one or two plain sentences starting with '- '. No heading, no preamble."
    )
    resp = _client().messages.create(
        model=config.BRIEF_MODEL, max_tokens=2000,
        output_config={"effort": "medium"},
        messages=[{"role": "user", "content": prompt}],
    )
    cost = spend.anthropic_cost(config.BRIEF_MODEL, resp.usage)
    spend.record("anthropic", 1, cost, f"brief {account['slug']}")
    text = "".join(b.text for b in resp.content if b.type == "text").strip()
    x("INSERT INTO ai_briefs (account_id, body, model) VALUES (%s,%s,%s)", (account["id"], text, config.BRIEF_MODEL))
    return text, None


def latest_brief(account_id):
    return q1("SELECT * FROM ai_briefs WHERE account_id=%s ORDER BY created_at DESC LIMIT 1", (account_id,))

