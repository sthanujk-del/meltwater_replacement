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
        "Each item's text is a set of mention windows: the title, the lead, and the paragraphs that mention the "
        "client or a matched search term (with one paragraph either side). Judge relevance on those windows. "
        "Items marked partial_text are paywalled: judge them on the title and snippet.\n"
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


def _item_block(r, account=None):
    """v3: the AI reads mention windows (spec 5.4), not just the first paragraphs."""
    from . import windows
    text = windows.build(r, account or {}, tuple(r.get("search_ids") or ()))
    r["_input_chars"] = len(text)
    return json.dumps({
        "id": r["id"], "outlet_or_author": r["outlet_or_author"], "platform": r["platform"],
        "language": r["language"], "partial_text": bool(r.get("paywall")) or r.get("extraction_method") == "snippet_only",
        "owned_by_client": bool(r.get("owned_by")), "text": text,
    }, ensure_ascii=False)


def pending_matches(limit=400):
    """(item, account) pairs that matched a search but have no verdict yet."""
    return q("""SELECT i.id, m.account_id, i.title, i.body, i.outlet_or_author, i.platform, i.language, i.paywall,
                       i.extraction_method, i.owned_by, array_agg(DISTINCT m.search_id) AS search_ids
                FROM matches m JOIN items i ON i.id = m.item_id
                LEFT JOIN ai_verdicts v ON v.item_id = m.item_id AND v.account_id = m.account_id
                WHERE v.item_id IS NULL
                GROUP BY i.id, m.account_id ORDER BY i.id DESC LIMIT %s""", (limit,))


def classify_batch(account, rows):
    est = len(rows) * 0.0005 + 0.002  # generous upper bound for a Haiku batch
    spend.guard("anthropic", est)
    client = _client()
    examples = triage_examples(account["id"])
    user = ((examples + "\n\n") if examples else "") + "Items:\n" + "\n".join(_item_block(r, account) for r in rows)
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


def apply_verdict(item_id, account_id, verdict, reason, sentiment, topics, model, source="ai", input_chars=None):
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
            x("""INSERT INTO ai_verdicts (item_id, account_id, verdict, reason, sentiment, topics, model, input_chars)
                 VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                 ON CONFLICT (item_id, account_id) DO UPDATE SET verdict=EXCLUDED.verdict, reason=EXCLUDED.reason,
                   sentiment=EXCLUDED.sentiment, topics=EXCLUDED.topics, model=EXCLUDED.model, created_at=now(),
                   input_chars=COALESCE(EXCLUDED.input_chars, ai_verdicts.input_chars)""",
              (item_id, account_id, verdict, reason, sentiment, topics, model, input_chars))


def run_filter(time_budget=None):
    """Classify pending matches in batches until done, capped, or out of time."""
    time_budget = time_budget or config.JOB_TIME_BUDGET
    start = time.time()
    stats = {"classified": 0, "relevant": 0, "irrelevant": 0, "uncertain": 0, "errors": 0}
    if not config.ANTHROPIC_API_KEY:
        stats["skipped"] = "ANTHROPIC_API_KEY not set"
        return stats
    accounts = {a["id"]: a for a in q("SELECT * FROM accounts")}
    pending = pending_matches(limit=120)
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
            ids = {r["id"]: r for r in batch}
            for res in results:
                if res["id"] not in ids:
                    continue
                apply_verdict(res["id"], acct_id, res["verdict"], res["reason"][:400], res["sentiment"],
                              [t[:40] for t in res["topics"][:4]], config.FILTER_MODEL,
                              input_chars=ids[res["id"]].get("_input_chars"))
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
    """Sonnet brief from enriched items only (spec 5.6). Every bullet cites its items as [#id]."""
    rows = q("""SELECT i.id, i.title, i.outlet_or_author, i.platform, i.source_type, i.published_at::date AS d,
                       v.sentiment, v.enrichment, i.metrics, i.story_cluster_id
                FROM items i JOIN ai_verdicts v ON v.item_id=i.id AND v.account_id=%s AND v.verdict='relevant'
                WHERE v.enrichment IS NOT NULL AND i.owned_by IS DISTINCT FROM %s
                  AND i.published_at >= now() - interval '7 days'
                  AND EXISTS (SELECT 1 FROM matches m WHERE m.item_id=i.id AND m.account_id=%s)
                ORDER BY i.published_at DESC LIMIT 120""", (account["id"], account["id"], account["id"]))
    if not rows:
        rows = q("""SELECT i.id, i.title, i.outlet_or_author, i.platform, i.source_type, i.published_at::date AS d,
                           v.sentiment, v.enrichment, i.metrics, i.story_cluster_id
                    FROM items i JOIN ai_verdicts v ON v.item_id=i.id AND v.account_id=%s AND v.verdict='relevant'
                    WHERE v.enrichment IS NOT NULL AND i.owned_by IS DISTINCT FROM %s
                    ORDER BY i.published_at DESC LIMIT 80""", (account["id"], account["id"]))
        if not rows:
            return None, "No enriched coverage yet to summarise. Run the AI filter and enrichment first."
    spend.guard("anthropic", 0.15)
    lines = []
    for r in rows:
        e = r["enrichment"] or {}
        quotes = "; ".join(f"{s.get('name')}: {s.get('quote')}" for s in (e.get("spokespeople") or [])[:2])
        lines.append(f"[#{r['id']}] {r['d']} | {r['source_type']}/{r['platform']} | {r['outlet_or_author']} | "
                     f"{r['sentiment']} | {e.get('prominence')} | {', '.join(e.get('topics') or [])} | "
                     f"{e.get('summary_en') or r['title']}" + (f" | quotes: {quotes}" if quotes else ""))
    prompt = (
        f"Enriched earned coverage for {account['name']} (most recent first). Each line starts with the item id:\n\n"
        + "\n".join(lines) +
        "\n\nWrite exactly five bullet points for the agency's account team: the main stories, the sentiment picture, "
        "notable outlets or social posts, a risk to watch, and one recommended action. Each bullet is one or two plain "
        "sentences starting with '- ' and must end with the ids of the items that support it, like [#12] [#40]. "
        "Use only the items above. No heading, no preamble."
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



# ---------------------------------------------------------------- enrichment (spec 5.5)

ENRICH_SCHEMA = {
    "type": "object",
    "properties": {
        "summary_en": {"type": "string"},
        "sentiment": {"type": "string", "enum": ["positive", "neutral", "negative"]},
        "sentiment_reason": {"type": "string"},
        "prominence": {"type": "string", "enum": ["headline", "lead", "body", "passing"]},
        "brand_mentions": {"type": "integer"},
        "spokespeople": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string"}, "role": {"type": "string"}, "quote": {"type": "string"}},
            "required": ["name", "role", "quote"], "additionalProperties": False}},
        "topics": {"type": "array", "items": {"type": "string"}},
        "competitors": {"type": "array", "items": {"type": "string"}},
        "article_type": {"type": "string", "enum": ["news", "feature", "review", "opinion", "press-release rewrite",
                                                     "interview", "social post", "video"]},
        "key_messages": {"type": "array", "items": {"type": "string"}},
        "press_release": {"type": "object", "properties": {
            "matched": {"type": "boolean"}, "similarity": {"type": "number"},
            "independent_commentary": {"type": "boolean"}, "note": {"type": "string"}},
            "required": ["matched", "similarity", "independent_commentary", "note"], "additionalProperties": False},
    },
    "required": ["summary_en", "sentiment", "sentiment_reason", "prominence", "brand_mentions", "spokespeople", "topics",
                 "competitors", "article_type", "key_messages", "press_release"],
    "additionalProperties": False,
}


def _press_release(account_id, published_at, item_id):
    """The client's owned press release published within ±3 days, if any."""
    if not published_at:
        return None
    return q1("""SELECT id, title, body, published_at FROM items WHERE owned_by=%s AND id<>%s AND source_type='news'
                 AND published_at BETWEEN %s - interval '3 days' AND %s + interval '3 days'
                 ORDER BY abs(extract(epoch FROM published_at - %s)) LIMIT 1""",
              (account_id, item_id, published_at, published_at, published_at))


def enrich_item(item, account):
    from . import windows
    spend.guard("anthropic", 0.01)
    pr = _press_release(account["id"], item["published_at"], item["id"])
    text = windows.build(item, account, tuple(item.get("search_ids") or ()))
    body_for_counts = (item["body"] or "")[:8000]
    prompt = (
        f"Client: {account['name']}. Competitors: {', '.join(account['competitors'] or [])}.\n"
        f"Client spokespeople: {', '.join(account.get('spokespeople') or [])}.\n"
        f"Client key messages: {json.dumps(account.get('key_messages') or [], ensure_ascii=False)}\n\n"
        f"ITEM ({item['platform']}, outlet: {item['outlet_or_author']}, language: {item['language']}):\n{text}\n\n"
        f"FULL TEXT FOR COUNTING MENTIONS (may be truncated):\n{body_for_counts}\n\n"
        + (f"CLIENT'S OWN PRESS RELEASE from {pr['published_at']:%d %b %Y}:\nTITLE: {pr['title']}\n{(pr['body'] or '')[:2500]}\n\n"
           if pr else "There is no client press release within ±3 days.\n\n")
        + "Return JSON:\n"
        "- summary_en: two sentences in English (translate if the source is Malay or Chinese).\n"
        "- sentiment towards the client brand, with a one-line sentiment_reason.\n"
        "- prominence: headline (client in the headline), lead (first paragraph), body, or passing mention.\n"
        "- brand_mentions: how many times the client or its brands are named.\n"
        "- spokespeople: people quoted (any organisation), with role and a verbatim quote of at most 25 words; "
        "empty if none.\n- topics: 1 to 5 short topic tags (e.g. 'Ready For Every Change campaign', 'MediAsas').\n"
        "- competitors: competitor brands mentioned.\n- article_type.\n"
        "- key_messages: which of the client key messages the item carries (copy them exactly), if any.\n"
        "- press_release: matched=true only if a press release is given above; similarity 0-1 between the item and "
        "the release; independent_commentary=true when the item adds content not in the release (e.g. quotes on a "
        "topic the release does not cover); note: one short line."
    )
    resp = _client().messages.create(
        model=config.FILTER_MODEL, max_tokens=1500,
        messages=[{"role": "user", "content": prompt}],
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": ENRICH_SCHEMA}},
    )
    cost = spend.anthropic_cost(config.FILTER_MODEL, resp.usage)
    spend.record("anthropic", 1, cost, f"enrich {account['slug']} #{item['id']}")
    data = json.loads(next(b.text for b in resp.content if b.type == "text"))
    if not pr:
        data["press_release"] = {"matched": False, "similarity": 0, "independent_commentary": True,
                                 "note": "No owned release within ±3 days"}
    else:
        data["press_release"]["release_item_id"] = pr["id"]
    for sp in data.get("spokespeople", []):
        words = (sp.get("quote") or "").split()
        if len(words) > 25:
            sp["quote"] = " ".join(words[:25]) + "…"
    from psycopg.types.json import Jsonb
    x("""UPDATE ai_verdicts SET enrichment=%s, sentiment=%s, topics=%s WHERE item_id=%s AND account_id=%s""",
      (Jsonb(data), data["sentiment"], [t[:60] for t in data["topics"][:5]], item["id"], account["id"]))
    return data


def run_enrichment(time_budget=40, limit=25):
    stats = {"enriched": 0, "errors": 0}
    if not config.ANTHROPIC_API_KEY:
        stats["skipped"] = "ANTHROPIC_API_KEY not set"
        return stats
    start = time.time()
    accounts = {a["id"]: a for a in q("SELECT * FROM accounts")}
    rows = q("""SELECT i.*, v.account_id, array_agg(DISTINCT m.search_id) AS search_ids
                FROM ai_verdicts v JOIN items i ON i.id=v.item_id
                JOIN matches m ON m.item_id=v.item_id AND m.account_id=v.account_id
                WHERE v.verdict='relevant' AND v.enrichment IS NULL
                GROUP BY i.id, v.account_id ORDER BY i.published_at DESC NULLS LAST LIMIT %s""", (limit,))
    for r in rows:
        if time.time() - start > time_budget:
            stats["stopped"] = "time budget"
            break
        try:
            enrich_item(r, accounts[r["account_id"]])
            stats["enriched"] += 1
        except spend.SpendCapExceeded as e:
            stats["stopped"] = str(e)
            break
        except Exception as e:
            log.exception("enrich failed")
            stats["errors"] += 1
            stats["last_error"] = str(e)[:300]
    stats["remaining"] = q1("""SELECT count(*) AS n FROM ai_verdicts WHERE verdict='relevant' AND enrichment IS NULL""")["n"]
    return stats
