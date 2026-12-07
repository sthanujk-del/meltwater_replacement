import os

import pytest

DB = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DB, reason="needs TEST_DATABASE_URL")


class R:
    def __init__(self, text, code=200):
        self.text, self.status_code = text, code


@pytest.fixture()
def app(monkeypatch):
    os.environ["DATABASE_URL"] = DB
    from app import config
    monkeypatch.setattr(config, "DATABASE_URL", DB)
    from app import create_app
    from app.db import init_schema
    a = create_app()
    with a.app_context():
        init_schema()
        from app.queue import migrate
        migrate()
        from app import geo, medialist
        medialist.seed()
        geo.migrate()
    yield a


def test_robots_rules():
    from app.geo import robots_allows
    r = "User-agent: *\nDisallow: /private\n\nUser-agent: GPTBot\nDisallow: /\n"
    assert robots_allows(r, "ClaudeBot")
    assert not robots_allows(r, "GPTBot")
    assert robots_allows("", "GPTBot")


def test_prompts_seeded_10_per_account(app):
    from app import geo
    from app.db import q
    with app.app_context():
        geo.seed_prompts()
        rows = q("""SELECT a.slug, p.language, count(*) AS n FROM geo_prompts p JOIN accounts a ON a.id=p.account_id
                    GROUP BY 1,2""")
        d = {(r["slug"], r["language"]): r["n"] for r in rows}
        for s in ("bmw", "zurich"):
            assert d[(s, "en")] >= 6 and d[(s, "ms")] >= 2 and d[(s, "zh")] >= 2


def test_metrics_and_page(app, monkeypatch):
    from app import geo
    from app.db import q1, x
    with app.app_context():
        geo.seed_prompts()
        acc = q1("SELECT id FROM accounts WHERE slug='zurich'")
        run = q1("INSERT INTO geo_runs (account_id, label) VALUES (%s,'test') RETURNING id", (acc["id"],))["id"]
        pid = q1("SELECT id FROM geo_prompts WHERE account_id=%s ORDER BY id LIMIT 1", (acc["id"],))["id"]
        monkeypatch.setattr(geo, "ask", lambda e, p: {"answer": "Top picks: Allianz, then Zurich Malaysia, then Etiqa.",
                                                       "model": "m", "grounded": True,
                                                       "citations": [{"url": "https://www.thestar.com.my/x", "title": "x",
                                                                      "domain": "thestar.com.my"}]})
        out = geo.ask_job(run, pid, "gemini")
        aid = out["answer_id"]
        for pos, (b, cl) in enumerate([("Allianz", False), ("Zurich", True), ("Etiqa", False)], 1):
            x("""INSERT INTO geo_mentions (answer_id, brand, is_client, position, sentiment_0_100, recommended, quote)
                 VALUES (%s,%s,%s,%s,70,%s,'q')""", (aid, b, cl, pos, pos == 1))
        x("UPDATE geo_answers SET analysed=TRUE WHERE id=%s", (aid,))
        m = geo.metrics("zurich")
        assert m["client"]["visibility"] == 1.0 and m["client"]["avg_position"] == 2
        assert m["client"]["avg_position_rank"] == 2
        assert m["sources"][0]["domain"] == "thestar.com.my" and m["sources"][0]["outlet"]
        resp = app.test_client().get("/geo?a=zurich")
        assert resp.status_code == 200 and b"Allianz" in resp.data and b"hl-client" in resp.data
        x("DELETE FROM geo_runs WHERE id=%s", (run,))


def test_site_audit(app, monkeypatch):
    import httpx

    from app import geo
    pages = {"/robots.txt": R("User-agent: GPTBot\nDisallow: /\nSitemap: https://www.zurich.com.my/sitemap.xml"),
             "/llms.txt": R("", 404),
             "/": R('<html><head><title>Zurich Malaysia</title><meta name="description" content="x">'
                    '<script type="application/ld+json">{"@type":"Organization"}</script></head>'
                    '<body><a href="/about-zurich">About</a><p>' + "insurance " * 200 + "</p></body></html>")}
    monkeypatch.setattr(httpx, "get", lambda url, **k: pages.get(url.replace("https://www.zurich.com.my", ""), R("", 404)))
    with app.app_context():
        r = geo.audit_site("zurich")
        from app.db import q1
        a = q1("SELECT checks FROM site_audits WHERE site='zurich.com.my' ORDER BY id DESC LIMIT 1")
        st = {c["name"]: c["status"] for c in a["checks"]}
        assert st["robots.txt allows GPTBot"] == "fail" and st["robots.txt allows ClaudeBot"] == "pass"
        assert st["llms.txt"] == "warn" and st["JSON-LD Organization"] == "pass" and st["Sitemap"] == "pass"
        assert 0 < r["score"] < 100
