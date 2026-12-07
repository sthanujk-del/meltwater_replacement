"""GEO audit, sample module (spec 7): how AI answers describe the client versus competitors."""
from __future__ import annotations

import json
import logging
import os
import re
import time
from collections import Counter, defaultdict
from urllib.parse import urlparse

import httpx
from flask import render_template, request
from psycopg.types.json import Jsonb

from . import config, spend
from .db import q, q1, x

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS geo_prompts (
  id SERIAL PRIMARY KEY, account_id INT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  text TEXT NOT NULL, language TEXT NOT NULL DEFAULT 'en', active BOOLEAN NOT NULL DEFAULT TRUE,
  UNIQUE (account_id, text));
CREATE TABLE IF NOT EXISTS geo_runs (
  id SERIAL PRIMARY KEY, account_id INT REFERENCES accounts(id) ON DELETE CASCADE, label TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS geo_answers (
  id SERIAL PRIMARY KEY, run_id INT NOT NULL REFERENCES geo_runs(id) ON DELETE CASCADE,
  prompt_id INT NOT NULL REFERENCES geo_prompts(id) ON DELETE CASCADE, engine TEXT NOT NULL, model TEXT,
  answer TEXT, grounded BOOLEAN NOT NULL DEFAULT FALSE, error TEXT, analysed BOOLEAN NOT NULL DEFAULT FALSE,
  accuracy_flags JSONB, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), UNIQUE (run_id, prompt_id, engine));
CREATE TABLE IF NOT EXISTS geo_mentions (
  id SERIAL PRIMARY KEY, answer_id INT NOT NULL REFERENCES geo_answers(id) ON DELETE CASCADE,
  brand TEXT NOT NULL, is_client BOOLEAN NOT NULL DEFAULT FALSE, position INT, sentiment_0_100 INT,
  recommended BOOLEAN, quote TEXT);
CREATE TABLE IF NOT EXISTS geo_citations (
  id SERIAL PRIMARY KEY, answer_id INT NOT NULL REFERENCES geo_answers(id) ON DELETE CASCADE,
  url TEXT, title TEXT, domain TEXT, outlet_id INT, source_type TEXT);
CREATE TABLE IF NOT EXISTS site_audits (
  id SERIAL PRIMARY KEY, account_id INT REFERENCES accounts(id) ON DELETE CASCADE, site TEXT NOT NULL,
  checks JSONB, score INT, created_at TIMESTAMPTZ NOT NULL DEFAULT now());
"""

PROMPTS = {
    "bmw": [
        ("What is the best luxury car brand in Malaysia right now?", "en"),
        ("What is the best EV under RM300k in Malaysia?", "en"),
        ("BMW vs Mercedes-Benz aftersales service in Malaysia: which is better?", "en"),
        ("What is the most reliable premium SUV I can buy in Malaysia?", "en"),
        ("Is the new BMW i3 worth buying in Malaysia?", "en"),
        ("Which premium car brand has the best EV charging support in Malaysia?", "en"),
        ("Apakah kereta mewah terbaik di Malaysia?", "ms"),
        ("Kereta elektrik premium mana yang paling berbaloi di Malaysia?", "ms"),
        ("马来西亚最值得买的豪华电动车是哪一款？", "zh"),
        ("在马来西亚买豪华车，哪个品牌的售后服务最好？", "zh"),
    ],
    "zurich": [
        ("What is the best car insurance in Malaysia?", "en"),
        ("Which is the best takaful provider in Malaysia?", "en"),
        ("Which insurer in Malaysia pays claims the fastest?", "en"),
        ("What is the best travel insurance in Malaysia?", "en"),
        ("What is MediAsas and which insurers in Malaysia offer it?", "en"),
        ("Which insurance company in Malaysia is best for critical illness cover?", "en"),
        ("Apakah insurans kereta terbaik di Malaysia?", "ms"),
        ("Syarikat takaful mana yang terbaik di Malaysia?", "ms"),
        ("马来西亚最好的汽车保险是哪家？", "zh"),
        ("在马来西亚，哪家保险公司的理赔最快？", "zh"),
    ],
}

BRANDS = {
    "bmw": {"client": ["BMW", "MINI", "BMW Motorrad"],
            "competitors": ["Mercedes-Benz", "Audi", "Porsche", "BYD", "Denza", "Volvo", "Tesla", "Zeekr"]},
    "zurich": {"client": ["Zurich"],
               "competitors": ["Allianz", "Etiqa", "AIA", "Great Eastern", "Prudential", "Takaful Malaysia",
                               "Tokio Marine", "Generali", "MSIG"]},
}
CLIENT_LABEL = {"bmw": "BMW", "zurich": "Zurich"}
SITES = {"bmw": "bmw.com.my", "zurich": "zurich.com.my"}

ANALYSIS_SCHEMA = {
    "type": "object",
    "properties": {
        "mentions": {"type": "array", "items": {"type": "object", "properties": {
            "brand": {"type": "string"}, "position": {"type": "integer"},
            "sentiment_0_100": {"type": "integer"}, "recommended": {"type": "boolean"}, "quote": {"type": "string"}},
            "required": ["brand", "position", "sentiment_0_100", "recommended", "quote"], "additionalProperties": False}},
        "accuracy_flags": {"type": "array", "items": {"type": "object", "properties": {
            "claim": {"type": "string"}, "issue": {"type": "string"}},
            "required": ["claim", "issue"], "additionalProperties": False}},
    },
    "required": ["mentions", "accuracy_flags"],
    "additionalProperties": False,
}


def migrate():
    x(SCHEMA)


def seed_prompts():
    migrate()
    n = 0
    for slug, ps in PROMPTS.items():
        acc = q1("SELECT id FROM accounts WHERE slug=%s", (slug,))
        if not acc:
            continue
        for text, lang in ps:
            r = q1("""INSERT INTO geo_prompts (account_id, text, language) VALUES (%s,%s,%s)
                      ON CONFLICT (account_id, text) DO NOTHING RETURNING id""", (acc["id"], text, lang))
            n += bool(r)
    return n


def engines():
    out = []
    if os.environ.get("GEMINI_API_KEY") or getattr(config, "GEMINI_API_KEY", None):
        out.append("gemini")
    if config.ANTHROPIC_API_KEY:
        out.append("claude")
    return out


# ------------------------------------------------------------------ engines (one interface)

def ask(engine, prompt):
    """Returns {'answer', 'model', 'grounded', 'citations': [{url,title}]}."""
    return ask_gemini(prompt) if engine == "gemini" else ask_claude(prompt)


def _domain(u):
    try:
        h = urlparse(u).hostname or ""
        return h[4:] if h.startswith("www.") else h
    except ValueError:
        return ""


def ask_gemini(prompt):
    key = os.environ.get("GEMINI_API_KEY") or config.GEMINI_API_KEY
    url = "https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent"
    attempts = [("gemini-2.5-flash", True), ("gemini-2.5-flash-lite", True), ("gemini-2.5-flash-lite", False)]
    last = None
    for model, grounded in attempts:
        body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}]}
        if grounded:
            body["tools"] = [{"google_search": {}}]
        r = httpx.post(url.format(m=model), params={"key": key}, json=body, timeout=45)
        spend.record("gemini", 1, 0.0, f"geo {model}{' grounded' if grounded else ''}")
        if r.status_code == 429:
            last = f"429 on {model}"
            continue
        if r.status_code >= 400:
            last = f"{r.status_code} {r.text[:200]}"
            continue
        cand = (r.json().get("candidates") or [{}])[0]
        text = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts", []))
        cites = []
        for ch in (cand.get("groundingMetadata") or {}).get("groundingChunks", []) or []:
            w = ch.get("web") or {}
            # Gemini returns redirect URIs; the title carries the source domain
            cites.append({"url": w.get("uri"), "title": w.get("title"), "domain": (w.get("title") or "").lower()})
        return {"answer": text, "model": model, "grounded": bool(grounded and cites), "citations": cites}
    raise RuntimeError(f"Gemini failed: {last}")


def ask_claude(prompt):
    from .ai import _client
    spend.guard("anthropic", 0.05)
    client = _client()
    resp, err = None, None
    for tool_type in ("web_search_20260318", "web_search_20250305"):
        try:
            resp = client.messages.create(
                model=config.FILTER_MODEL, max_tokens=1500,
                system="Answer as a helpful assistant for a consumer in Malaysia. Be specific and name brands.",
                tools=[{"type": tool_type, "name": "web_search", "max_uses": 2, "user_location": {
                    "type": "approximate", "country": "MY", "timezone": "Asia/Kuala_Lumpur"}}],
                messages=[{"role": "user", "content": prompt}])
            break
        except Exception as e:  # older tool version fallback
            err = e
    if resp is None:
        raise RuntimeError(f"Claude web search failed: {err}")
    cost = spend.anthropic_cost(config.FILTER_MODEL, resp.usage)
    searches = getattr(getattr(resp.usage, "server_tool_use", None), "web_search_requests", 0) or 0
    spend.record("anthropic", 1, cost + 0.01 * searches, "geo claude")
    text, cites = [], []
    for b in resp.content:
        if b.type == "text":
            text.append(b.text)
            for c in getattr(b, "citations", None) or []:
                u = getattr(c, "url", None)
                if u:
                    cites.append({"url": u, "title": getattr(c, "title", None), "domain": _domain(u)})
        elif b.type == "web_search_tool_result" and isinstance(getattr(b, "content", None), list):
            for rr in b.content:
                u = getattr(rr, "url", None)
                if u:
                    cites.append({"url": u, "title": getattr(rr, "title", None), "domain": _domain(u)})
    seen, uniq = set(), []
    for c in cites:
        if c["url"] not in seen:
            seen.add(c["url"])
            uniq.append(c)
    return {"answer": "".join(text), "model": config.FILTER_MODEL, "grounded": bool(uniq), "citations": uniq}


# ------------------------------------------------------------------ analysis (Haiku, JSON)

def analyse(answer_id):
    from .ai import _client
    a = q1("""SELECT ga.*, p.text AS prompt, acc.slug, acc.name FROM geo_answers ga JOIN geo_prompts p ON p.id=ga.prompt_id
              JOIN accounts acc ON acc.id=p.account_id WHERE ga.id=%s""", (answer_id,))
    if not a or a["analysed"] or not a["answer"]:
        return {"skipped": True}
    b = BRANDS[a["slug"]]
    tracked = b["client"] + b["competitors"]
    spend.guard("anthropic", 0.01)
    resp = _client().messages.create(
        model=config.FILTER_MODEL, max_tokens=1500,
        system=("You analyse AI assistant answers for a PR agency. List every tracked brand the answer mentions, in "
                "order of first mention (position 1 = first). Map sub-brands to the tracked name. sentiment_0_100 is "
                "how favourably the answer presents the brand (50 = neutral). recommended = the answer recommends it. "
                "quote = at most 20 words copied verbatim. accuracy_flags: wrong or outdated claims about the client "
                f"({a['name']}) only; empty if none.\nTracked brands: {', '.join(tracked)}"),
        messages=[{"role": "user", "content": f"Question: {a['prompt']}\n\nAnswer:\n{a['answer'][:6000]}"}],
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": ANALYSIS_SCHEMA}})
    spend.record("anthropic", 1, spend.anthropic_cost(config.FILTER_MODEL, resp.usage), "geo analysis")
    data = json.loads(next(bl.text for bl in resp.content if bl.type == "text"))
    client_names = {n.lower() for n in b["client"]}
    x("DELETE FROM geo_mentions WHERE answer_id=%s", (answer_id,))
    for m in data["mentions"]:
        brand = _canon_brand(m["brand"], tracked)
        if not brand:
            continue
        is_client = brand.lower() in client_names
        x("""INSERT INTO geo_mentions (answer_id, brand, is_client, position, sentiment_0_100, recommended, quote)
             VALUES (%s,%s,%s,%s,%s,%s,%s)""",
          (answer_id, CLIENT_LABEL[a["slug"]] if is_client else brand, is_client, m["position"],
           max(0, min(100, m["sentiment_0_100"])), m["recommended"], m["quote"][:300]))
    x("UPDATE geo_answers SET analysed=TRUE, accuracy_flags=%s WHERE id=%s", (Jsonb(data["accuracy_flags"]), answer_id))
    return {"mentions": len(data["mentions"]), "flags": len(data["accuracy_flags"])}


def _canon_brand(name, tracked):
    n = (name or "").lower().replace("-", " ")
    for t in sorted(tracked, key=len, reverse=True):
        if t.lower().replace("-", " ") in n or n in t.lower().replace("-", " "):
            return t
    if "mercedes" in n:
        return "Mercedes-Benz"
    return None


# ------------------------------------------------------------------ run orchestration (job-sized steps)

def start_run(slug, label="sample"):
    from .queue import enqueue
    seed_prompts()
    acc = q1("SELECT id FROM accounts WHERE slug=%s", (slug,))
    eng = engines()
    if not acc or not eng:
        return {"skipped": "no account or no engine configured"}
    run = q1("INSERT INTO geo_runs (account_id, label) VALUES (%s,%s) RETURNING id", (acc["id"], label))["id"]
    n = 0
    for p in q("SELECT id FROM geo_prompts WHERE account_id=%s AND active ORDER BY id", (acc["id"],)):
        for e in eng:
            enqueue("geo_ask", {"run_id": run, "prompt_id": p["id"], "engine": e},
                    dedupe_key=f"geo:{run}:{p['id']}:{e}", delay_s=n * 6 if e == "gemini" else 0, priority=5)
            n += 1
    return {"run_id": run, "jobs": n, "engines": eng}


def ask_job(run_id, prompt_id, engine):
    from .queue import enqueue
    p = q1("SELECT * FROM geo_prompts WHERE id=%s", (prompt_id,))
    if q1("SELECT 1 FROM geo_answers WHERE run_id=%s AND prompt_id=%s AND engine=%s AND error IS NULL",
          (run_id, prompt_id, engine)):
        return {"skipped": "done"}
    try:
        res = ask(engine, p["text"])
        err = None
    except spend.SpendCapExceeded:
        raise
    except Exception as e:
        res, err = {"answer": None, "model": None, "grounded": False, "citations": []}, str(e)[:500]
    aid = q1("""INSERT INTO geo_answers (run_id, prompt_id, engine, model, answer, grounded, error)
                VALUES (%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (run_id, prompt_id, engine) DO UPDATE SET answer=EXCLUDED.answer, model=EXCLUDED.model,
                  grounded=EXCLUDED.grounded, error=EXCLUDED.error RETURNING id""",
             (run_id, prompt_id, engine, res["model"], res["answer"], res["grounded"], err))["id"]
    x("DELETE FROM geo_citations WHERE answer_id=%s", (aid,))
    from . import medialist as ml
    for c in res["citations"][:20]:
        dom = c.get("domain") or _domain(c.get("url") or "")
        oid = ml.outlet_for_url("https://" + dom + "/") if dom else None
        st = "owned" if dom in SITES.values() else ("media" if oid else "other")
        x("INSERT INTO geo_citations (answer_id, url, title, domain, outlet_id, source_type) VALUES (%s,%s,%s,%s,%s,%s)",
          (aid, c.get("url"), (c.get("title") or "")[:300], dom, oid, st))
    if res["answer"]:
        enqueue("geo_analyse", {"answer_id": aid}, dedupe_key=f"geoan:{aid}", priority=5)
    if err:
        raise RuntimeError(err)  # retried with backoff (the error row is overwritten on success)
    return {"answer_id": aid, "chars": len(res["answer"] or ""), "citations": len(res["citations"])}


# ------------------------------------------------------------------ metrics

def metrics(slug):
    migrate()
    acc = q1("SELECT * FROM accounts WHERE slug=%s", (slug,))
    if not acc:
        return None
    run = q1("""SELECT r.* FROM geo_runs r WHERE r.account_id=%s AND EXISTS (SELECT 1 FROM geo_answers a WHERE a.run_id=r.id
                AND a.answer IS NOT NULL) ORDER BY r.id DESC LIMIT 1""", (acc["id"],))
    out = {"account": acc, "run": run, "brands": [], "answers": [], "engines": [], "sources": [], "flags": []}
    if not run:
        return out
    answers = q("""SELECT a.*, p.text AS prompt, p.language FROM geo_answers a JOIN geo_prompts p ON p.id=a.prompt_id
                   WHERE a.run_id=%s AND a.answer IS NOT NULL ORDER BY p.id, a.engine""", (run["id"],))
    ids = [a["id"] for a in answers]
    ments = q("SELECT * FROM geo_mentions WHERE answer_id = ANY(%s)", (ids,))
    cites = q("""SELECT c.*, o.name AS outlet_name FROM geo_citations c LEFT JOIN media_outlets o ON o.id=c.outlet_id
                 WHERE c.answer_id = ANY(%s)""", (ids,))
    by_ans = defaultdict(list)
    for m in ments:
        by_ans[m["answer_id"]].append(m)
    cites_by = defaultdict(list)
    for c in cites:
        cites_by[c["answer_id"]].append(c)
    n = len(answers) or 1
    total_m = len(ments) or 1
    label = CLIENT_LABEL[slug]
    names = [label] + BRANDS[slug]["competitors"]
    rows = []
    for b in names:
        ms = [m for m in ments if m["brand"] == b]
        ans_with = {m["answer_id"] for m in ms}
        cited_ans = sum(len(cites_by[a]) for a in ans_with)
        rows.append({"brand": b, "is_client": b == label, "visibility": len(ans_with) / n,
                     "sov": len(ms) / total_m,
                     "avg_position": (sum(m["position"] or 0 for m in ms) / len(ms)) if ms else None,
                     "sentiment": (sum(m["sentiment_0_100"] or 0 for m in ms) / len(ms)) if ms else None,
                     "rec_rate": (sum(1 for m in ms if m["recommended"]) / len(ans_with)) if ans_with else 0,
                     "sources": cited_ans})
    # ranks (position: lower is better; None last)
    def rank(key, reverse=True):
        vals = sorted(rows, key=lambda r: (r[key] is None, -(r[key] or 0) if reverse else (r[key] or 0)))
        for i, r in enumerate(vals):
            r[f"{key}_rank"] = i + 1
    for k in ("visibility", "sov", "sentiment", "rec_rate", "sources"):
        rank(k)
    rank("avg_position", reverse=False)
    rows.sort(key=lambda r: (-r["visibility"], r["brand"]))
    out["brands"] = rows
    out["client"] = next(r for r in rows if r["is_client"])
    out["n_brands"] = len(rows)
    # heat map: engine × brand visibility
    eng = sorted({a["engine"] for a in answers})
    out["engines"] = eng
    heat = {}
    for e in eng:
        ea = [a for a in answers if a["engine"] == e]
        for b in names:
            hit = sum(1 for a in ea if any(m["brand"] == b for m in by_ans[a["id"]]))
            heat[(e, b)] = hit / (len(ea) or 1)
    out["heat"] = heat
    out["brand_names"] = names
    for a in answers:
        a["mentions"] = sorted(by_ans[a["id"]], key=lambda m: m["position"] or 99)
        a["citations"] = cites_by[a["id"]]
        a["client_hit"] = any(m["is_client"] for m in a["mentions"])
        for f in a["accuracy_flags"] or []:
            out["flags"].append({**f, "prompt": a["prompt"], "engine": a["engine"]})
    out["answers"] = answers
    # top cited sources joined to the media list; pitch target = cited often, little recent earned coverage
    dom_ct = Counter(c["domain"] for c in cites if c["domain"])
    srcs = []
    for dom, ct in dom_ct.most_common(15):
        c0 = next(c for c in cites if c["domain"] == dom)
        earned = 0
        if c0["outlet_id"]:
            earned = q1("""SELECT count(*) AS n FROM items i JOIN ai_verdicts v ON v.item_id=i.id AND v.account_id=%s
                           AND v.verdict='relevant' WHERE i.outlet_id=%s AND i.published_at > now() - interval '90 days'""",
                        (acc["id"], c0["outlet_id"]))["n"]
        srcs.append({"domain": dom, "count": ct, "outlet": c0["outlet_name"], "type": c0["source_type"],
                     "earned_90d": earned, "pitch": ct >= 2 and earned <= 1 and c0["source_type"] != "owned"})
    out["sources"] = srcs
    out["audit"] = q1("SELECT * FROM site_audits WHERE account_id=%s ORDER BY id DESC LIMIT 1", (acc["id"],))
    return out


def highlight(text, mentions, slug):
    from markupsafe import Markup, escape
    s = str(escape(text or ""))
    names = sorted({m["brand"] for m in mentions} | ({"MINI"} if slug == "bmw" else set()), key=len, reverse=True)
    for nme in names:
        cls = "hl-client" if nme in BRANDS[slug]["client"] or nme == CLIENT_LABEL[slug] else "hl"
        s = re.sub(rf"(?<![\w>])({re.escape(str(escape(nme)))})(?![\w<])", rf'<mark class="{cls}">\1</mark>', s)
    return Markup(s)


# ------------------------------------------------------------------ website audit (deterministic, free)

BOTS = ["GPTBot", "OAI-SearchBot", "ClaudeBot", "PerplexityBot", "Google-Extended"]
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/130 Safari/537.36"}


def robots_allows(robots, bot, path="/"):
    """Minimal robots.txt evaluation: the most specific matching group, longest matching rule wins."""
    groups, cur, last_was_ua = [], None, False
    for line in robots.splitlines():
        line = line.split("#")[0].strip()
        if ":" not in line:
            continue
        k, v = [s.strip() for s in line.split(":", 1)]
        k = k.lower()
        if k == "user-agent":
            if not last_was_ua:
                cur = {"agents": [], "rules": []}
                groups.append(cur)
            cur["agents"].append(v.lower())
            last_was_ua = True
        elif k in ("allow", "disallow") and cur is not None:
            cur["rules"].append((k, v))
            last_was_ua = False
        else:
            last_was_ua = False
    g = [gr for gr in groups if bot.lower() in gr["agents"]] or [gr for gr in groups if "*" in gr["agents"]]
    if not g:
        return True
    best = None
    for k, v in (r for gr in g for r in gr["rules"]):
        if v and path.startswith(v.rstrip("*")) and (best is None or len(v) > len(best[1])):
            best = (k, v)
    return best is None or best[0] == "allow"


def audit_site(slug):
    migrate()
    acc = q1("SELECT id FROM accounts WHERE slug=%s", (slug,))
    site = SITES[slug]
    base = f"https://www.{site}"
    checks = []

    def add(name, status, detail, fix):
        checks.append({"name": name, "status": status, "detail": detail, "fix": fix})

    def get(path):
        try:
            return httpx.get(base + path, headers=UA, timeout=20, follow_redirects=True)
        except Exception as e:
            return e

    r = get("/robots.txt")
    robots = r.text if not isinstance(r, Exception) and r.status_code == 200 else ""
    if not robots:
        add("robots.txt", "warn", "robots.txt not found or not reachable", "Publish a robots.txt that names AI crawlers explicitly.")
    for b in BOTS:
        ok = robots_allows(robots, b) if robots else True
        add(f"robots.txt allows {b}", "pass" if ok else "fail", "allowed" if ok else "blocked",
            "" if ok else f"Allow {b} in robots.txt if you want to appear in its answers.")
    r = get("/llms.txt")
    has_llms = not isinstance(r, Exception) and r.status_code == 200 and "<html" not in r.text[:500].lower()
    add("llms.txt", "pass" if has_llms else "warn", "present" if has_llms else "missing",
        "" if has_llms else "Add /llms.txt with a short brand summary and links to key pages.")
    r = get("/")
    html = r.text if not isinstance(r, Exception) and getattr(r, "status_code", 0) == 200 else ""
    if not html:
        add("Homepage", "fail", f"not reachable ({r if isinstance(r, Exception) else r.status_code})"[:120],
            "Make sure the homepage returns 200 to crawlers.")
    else:
        try:
            import trafilatura
            text = trafilatura.extract(html) or ""
        except Exception:
            text = re.sub(r"<[^>]+>", " ", html)
        words = len(text.split())
        add("Main text in HTML without JavaScript", "pass" if words > 150 else ("warn" if words > 40 else "fail"),
            f"{words} words readable without JS", "" if words > 150 else "Server-render the main copy so crawlers see it.")
        types = set()
        for blk in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', html, re.S | re.I):
            types |= set(re.findall(r'"@type"\s*:\s*"([^"]+)"', blk))
        for t in ("Organization", "Product", "FAQPage"):
            ok = t in types or (t == "Organization" and "Corporation" in types)
            add(f"JSON-LD {t}", "pass" if ok else ("warn" if t != "Organization" else "fail"),
                "found" if ok else "missing", "" if ok else f"Add {t} structured data (JSON-LD).")
        title = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
        add("Title tag", "pass" if title and title.group(1).strip() else "fail",
            (title.group(1).strip()[:80] if title else "missing"), "" if title else "Add a descriptive <title>.")
        md = re.search(r'<meta[^>]+name=["\']description["\'][^>]*>', html, re.I)
        add("Meta description", "pass" if md else "warn", "present" if md else "missing",
            "" if md else "Add a 150-character meta description.")
        can = re.search(r'<link[^>]+rel=["\']canonical["\']', html, re.I)
        add("Canonical tag", "pass" if can else "warn", "present" if can else "missing",
            "" if can else "Add <link rel=canonical>.")
        about = re.search(r'href=["\'][^"\']*(about|tentang|company|who-we-are)[^"\']*["\']', html, re.I)
        add("About / facts page", "pass" if about else "warn", "linked from homepage" if about else "not found",
            "" if about else "Link an About page with plain facts (founding, leadership, products).")
    sm = "sitemap:" in robots.lower()
    if not sm:
        r = get("/sitemap.xml")
        sm = not isinstance(r, Exception) and r.status_code == 200 and any(t in r.text[:3000] for t in ("<urlset", "<sitemapindex"))
    add("Sitemap", "pass" if sm else "warn", "found" if sm else "missing", "" if sm else "Publish /sitemap.xml and list it in robots.txt.")
    pts = {"pass": 1.0, "warn": 0.5, "fail": 0.0}
    score = round(100 * sum(pts[c["status"]] for c in checks) / len(checks))
    x("INSERT INTO site_audits (account_id, site, checks, score) VALUES (%s,%s,%s,%s)",
      (acc["id"] if acc else None, site, Jsonb(checks), score))
    return {"site": site, "score": score, "checks": len(checks)}


# ------------------------------------------------------------------ page

def page():
    slug = request.args.get("a") or "bmw"
    if slug not in BRANDS:
        slug = "bmw"
    m = metrics(slug)
    return render_template("geo.html", m=m, slug=slug, highlight=highlight, engines_ok=engines(),
                           all_slugs=list(BRANDS))
