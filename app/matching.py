"""Stage 1: run Boolean searches against stored items. No paid calls here."""
from __future__ import annotations

from .boolean.engine import Document, parse
from .db import get_conn, q, transaction

# In-process cache of prepared documents: item_id -> (fetched_at, Document).
# Warm serverless instances reuse it, so editor previews stay fast.
_DOC_CACHE: dict[int, tuple] = {}


def _load_docs(item_ids=None):
    sel = """SELECT i.id, i.title, i.body, i.is_malaysian_source, i.language, i.fetched_at, i.platform,
                    i.outlet_id, o.slug AS outlet_slug
             FROM items i LEFT JOIN media_outlets o ON o.id=i.outlet_id"""
    if item_ids is None:
        rows = q(sel)
    else:
        if not item_ids:
            return {}
        rows = q(sel + " WHERE i.id = ANY(%s)", (list(item_ids),))
    docs = {}
    live = set()
    for r in rows:
        live.add(r["id"])
        key = (r["fetched_at"], r["outlet_id"])
        cached = _DOC_CACHE.get(r["id"])
        if cached and cached[0] == key:
            docs[r["id"]] = cached[1]
            continue
        d = Document(f"{r['title'] or ''}\n{r['body'] or ''}", r["is_malaysian_source"], r["language"],
                     platform=r["platform"], outlet_slug=r["outlet_slug"], on_medialist=r["outlet_id"] is not None)
        _DOC_CACHE[r["id"]] = (key, d)
        docs[r["id"]] = d
    if item_ids is None:
        for k in list(_DOC_CACHE):
            if k not in live:
                del _DOC_CACHE[k]
    return docs


def evaluate(query_text: str, account_id: int | None = None):
    """Parse + run a query over every stored item. Returns (parse_result, set(item_ids)).
    Items rejected for this account (fingerprinted) are excluded."""
    res = parse(query_text)
    if not res.ok:
        return res, set()
    docs = _load_docs()
    hits = {iid for iid, d in docs.items() if res.matches(d)}
    if account_id is not None and hits:
        rej = q("""SELECT i.id FROM items i JOIN rejected_fingerprints r
                   ON r.url_hash = i.url_hash AND r.account_id = %s WHERE i.id = ANY(%s)""",
                (account_id, list(hits)))
        hits -= {r["id"] for r in rej}
    return res, hits


def current_matches(search_id: int) -> set:
    return {r["item_id"] for r in q("SELECT item_id FROM matches WHERE search_id=%s", (search_id,))}


def rerun_search(search_id: int):
    """Re-run one search over all stored items and sync the matches table. Returns (added, removed)."""
    s = q("SELECT id, account_id, query_text, is_active FROM searches WHERE id=%s", (search_id,))[0]
    old = current_matches(search_id)
    if not s["is_active"]:
        new = set()
    else:
        res, new = evaluate(s["query_text"], s["account_id"])
        if not res.ok:
            return set(), set()
    added, removed = new - old, old - new
    with transaction():
        if removed:
            q("DELETE FROM matches WHERE search_id=%s AND item_id = ANY(%s)", (search_id, list(removed)))
        if added:
            with get_conn().cursor() as cur:
                cur.executemany(
                    "INSERT INTO matches (item_id, search_id, account_id) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                    [(iid, search_id, s["account_id"]) for iid in added])
    return added, removed


def match_items(item_ids):
    """Run every active search over newly collected items. Returns number of new matches."""
    if not item_ids:
        return 0
    docs = _load_docs(item_ids)
    searches = q("SELECT id, account_id, query_text FROM searches WHERE is_active")
    rows = []
    for s in searches:
        res = parse(s["query_text"])
        if not res.ok:
            continue
        for iid, d in docs.items():
            if res.matches(d):
                rows.append((iid, s["id"], s["account_id"]))
    if rows:
        rej = {(r["id"], r["account_id"]) for r in q(
            """SELECT i.id, r.account_id FROM items i JOIN rejected_fingerprints r ON r.url_hash=i.url_hash
               WHERE i.id = ANY(%s)""", (list(item_ids),))}
        rows = [r for r in rows if (r[0], r[2]) not in rej]

        with get_conn().cursor() as cur:
            cur.executemany(
                "INSERT INTO matches (item_id, search_id, account_id) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING", rows)
    return len(rows)


def rematch_all():
    for s in q("SELECT id FROM searches"):
        rerun_search(s["id"])
