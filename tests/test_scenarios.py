import os
from datetime import datetime, timezone

import pytest

DB = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DB, reason="needs TEST_DATABASE_URL")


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
        from app import medialist
        medialist.seed()
        from app.seed_v3 import seed_v3
        seed_v3()
    yield a


def test_scenario_b_scores_found_owned_and_missed(app):
    from psycopg.types.json import Jsonb

    from app import scenarios as sc
    from app.db import q1, x
    from app.ingest.common import normalise_url, url_hash
    with app.app_context():
        acc = q1("SELECT id FROM accounts WHERE slug='zurich'")
        sid = q1("SELECT id FROM searches WHERE account_id=%s AND name='MediAsas commentary'", (acc["id"],))["id"]
        urls = ["https://junipersjournal.com/zurich-malaysia-reimagines-care-for-what-matters-through-lifes-constant-changes/",
                "https://www.zurich.com.my/about-zurich/zurich-in-the-news/2026/2026-09-02"]
        for u in urls:
            x("DELETE FROM items WHERE url_hash=%s", (url_hash(normalise_url(u)),))
        ids = []
        for u, owned in zip(urls, (None, acc["id"])):
            n = normalise_url(u)
            ids.append(q1("""INSERT INTO items (source_type, platform, url, url_hash, title, body, published_at, owned_by)
                             VALUES ('news','web',%s,%s,'Zurich MediAsas','Junior Cho on MediAsas',%s,%s) RETURNING id""",
                          (n, url_hash(n), datetime(2026, 9, 3, 4, tzinfo=timezone.utc), owned))["id"])
        x("INSERT INTO matches (item_id, search_id, account_id) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING", (ids[0], sid, acc["id"]))
        x("""INSERT INTO ai_verdicts (item_id, account_id, verdict, reason, sentiment, topics, model, enrichment)
             VALUES (%s,%s,'relevant','ok','positive','{}','test',%s) ON CONFLICT DO NOTHING""",
          (ids[0], acc["id"], Jsonb({"spokespeople": [{"name": "Junior Cho"}], "topics": ["MediAsas"]})))
        r = sc.score("B")
        assert r["found"] == 1 and r["truth"] == 7
        assert r["owned_excluded"] is True
        assert r["tags"]["junior_cho"] == 1.0
        assert any(m["reason"] == "not collected" for m in r["missed"])
        for i in ids:
            x("DELETE FROM items WHERE id=%s", (i,))


def test_scenarios_page_renders(app):
    with app.app_context():
        resp = app.test_client().get("/admin/scenarios")
        assert resp.status_code == 200 and b"Scenario B" in resp.data
