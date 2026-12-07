"""Mention windows (spec 5.4): what Claude reads for an item × account match."""
from __future__ import annotations

import re
from functools import lru_cache

from .boolean.engine import Document, parse
from .db import q

MAX_CHARS = 2500
LEAD_CHARS = 600
MAX_PARAS = 6

BRAND_NAMES = {"bmw": ["BMW", "MINI", "Motorrad", "宝马"], "zurich": ["Zurich", "苏黎世", "Takaful"]}


@lru_cache(maxsize=64)
def _terms_for(search_ids: tuple):
    terms = []
    for s in q("SELECT query_text FROM searches WHERE id = ANY(%s)", (list(search_ids),)):
        res = parse(s["query_text"])
        if res.ok:
            terms.extend(res.terms)
    return terms


def paragraphs(body: str):
    parts = [p.strip() for p in re.split(r"\n\s*\n|\n", body or "") if p.strip()]
    # very long single-block texts (some extractors) → split into ~sentence groups
    out = []
    for p in parts:
        if len(p) > 1200:
            sents = re.split(r"(?<=[.!?。！？])\s+", p)
            buf = ""
            for s in sents:
                if len(buf) + len(s) > 600 and buf:
                    out.append(buf.strip())
                    buf = ""
                buf += s + " "
            if buf.strip():
                out.append(buf.strip())
        else:
            out.append(p)
    return out


def _hits(para, terms):
    d = Document(para)
    return any(t.spans(d) for t in terms)


def build(item, account, search_ids=()):
    """Title + first 600 chars + up to 6 paragraphs that mention a matched term, a brand or a spokesperson,
    each with one paragraph either side; capped at ~2,500 characters."""
    title = item.get("title") or ""
    body = item.get("body") or ""
    lead = body[:LEAD_CHARS]
    paras = paragraphs(body)
    names = BRAND_NAMES.get(account.get("slug"), []) + [account.get("name") or ""] + list(account.get("spokespeople") or [])
    name_rx = re.compile("|".join(re.escape(n) for n in names if n), re.I) if any(names) else None
    terms = _terms_for(tuple(sorted(search_ids))) if search_ids else []
    strong, weak = [], []
    for i, p in enumerate(paras):
        if name_rx and name_rx.search(p):
            strong.append(i)
        elif terms and _hits(p, terms):
            weak.append(i)
    chosen = (strong + weak)[:MAX_PARAS]
    keep = set()
    for i in chosen:
        keep.update({i - 1, i, i + 1})
    keep = sorted(k for k in keep if 0 <= k < len(paras))
    out = [f"TITLE: {title}", f"LEAD: {lead}"]
    used = len(out[0]) + len(out[1])
    last = None
    for k in keep:
        p = paras[k]
        if p[:200] in lead:
            continue
        if used + len(p) > MAX_CHARS:
            p = p[: max(0, MAX_CHARS - used)]
            if len(p) < 80:
                break
        out.append(("[…] " if last is not None and k != last + 1 else "") + p)
        used += len(p)
        last = k
    return "\n".join(out)[: MAX_CHARS + 200]
