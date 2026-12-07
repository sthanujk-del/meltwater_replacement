import os
from datetime import date

import pytest

DB = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DB, reason="needs TEST_DATABASE_URL")


class R:
    def __init__(self, data, code=200):
        self._d, self.status_code, self.text = data, code, str(data)

    def json(self):
        return self._d


@pytest.fixture()
def app(monkeypatch):
    os.environ["DATABASE_URL"] = DB
    from app import config
    monkeypatch.setattr(config, "DATABASE_URL", DB)
    monkeypatch.setenv("APIFY_TOKEN", "test-token")
    from app import create_app
    from app.db import init_schema, x
    a = create_app()
    with a.app_context():
        init_schema()
        from app.queue import migrate
        migrate()
        from app import apify, medialist
        medialist.seed()
        medialist.lookup_cache_clear()
        apify.seed_sources()
        x("DELETE FROM apify_runs WHERE run_id LIKE 'test-%%'")
        x("DELETE FROM items WHERE url LIKE '%%instagram.com/p/TESTECHO%%' OR url LIKE '%%tiktok.com/@carlistmy/video/999%%'")
        x("DELETE FROM spend_log WHERE note LIKE '%%test-run%%'")
    yield a


IG = [
    {"shortCode": "TESTECHO1", "url": "https://www.instagram.com/p/TESTECHO1/", "caption": "First drive: new BMW i3 in Marseille",
     "ownerUsername": "carlistmy", "coauthorProducers": [{"username": "hans.cheong.my"}], "likesCount": 1200,
     "commentsCount": 45, "videoPlayCount": 30000, "timestamp": "2026-10-25T10:00:00.000Z", "type": "Video"},
    # same joint post seen again from Hans Cheong's profile: must be stored once
    {"shortCode": "TESTECHO1", "url": "https://www.instagram.com/p/TESTECHO1/", "caption": "First drive: new BMW i3 in Marseille",
     "ownerUsername": "hans.cheong.my", "likesCount": 1300, "commentsCount": 46, "timestamp": "2026-10-25T10:00:00.000Z"},
    {"shortCode": "TESTECHO2", "url": "https://www.instagram.com/p/TESTECHO2/", "caption": "Old reveal",
     "ownerUsername": "carlistmy", "likesCount": 1, "timestamp": "2026-09-30T10:00:00.000Z"},
]


def test_normalise_tiktok_metrics():
    from app.apify import normalise
    n = normalise("tiktok", {"webVideoUrl": "https://www.tiktok.com/@carlistmy/video/999", "text": "BMW M350",
                             "authorMeta": {"name": "carlistmy"}, "diggCount": 10, "commentCount": 2, "playCount": 500,
                             "shareCount": 3, "collectCount": 4, "createTimeISO": "2026-10-20T01:00:00Z"})
    assert n["metrics"] == {"likes": 10, "comments": 2, "views": 500, "shares": 3, "saves": 4}
    assert n["raw_handle"] == "carlistmy" and n["published_at"].day == 20


def test_start_and_ingest_run(app, monkeypatch):
    import httpx

    from app import apify
    from app.db import q, q1
    calls = {}

    def fake_post(url, params=None, json=None, timeout=None):
        calls["post"] = (url, json, params)
        return R({"data": {"id": "test-run1", "status": "RUNNING", "defaultDatasetId": "ds1"}}, 201)

    def fake_get(url, params=None, timeout=None):
        if "actor-runs" in url:
            return R({"data": {"status": "SUCCEEDED", "usageTotalUsd": 0.05, "defaultDatasetId": "ds1"}})
        return R(IG)

    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setattr(httpx, "get", fake_get)
    with app.app_context():
        res = apify.start_run("instagram", "posts", ["carlistmy", "hans.cheong.my"], date(2026, 10, 18), date(2026, 11, 23),
                              limit=20, tag="test")
        assert res["run_id"] == "test-run1"
        assert "apify~instagram-scraper" in calls["post"][0]
        assert calls["post"][1]["onlyPostsNewerThan"] == "2026-10-18"
        out = apify.ingest_run("test-run1")
        assert out["new"] == 1  # joint post once; out-of-window reveal dropped
        rows = q("SELECT * FROM items WHERE url LIKE '%%TESTECHO%%'")
        assert len(rows) == 1
        it = rows[0]
        assert it["platform"] == "instagram" and it["outlet_id"] and it["metrics"]["views"] == 30000
        assert it["metrics"]["likes"] == 1300  # refreshed from the second sighting
        assert apify.ingest_run("test-run1")["skipped"] == "already ingested"
        run = q1("SELECT * FROM apify_runs WHERE run_id='test-run1'")
        assert float(run["cost_usd"]) == 0.05
        # reservation + settlement net to the real cost
        net = q1("SELECT sum(est_cost_usd) AS s FROM spend_log WHERE note LIKE '%%test-run1%%'")["s"]
        assert abs(float(net) - 0.05) < 1e-6


def test_skips_without_token(app, monkeypatch):
    monkeypatch.delenv("APIFY_TOKEN")
    from app import apify
    monkeypatch.setattr(apify, "TOKEN", None)
    with app.app_context():
        assert "skipped" in apify.start_run("instagram", "posts", ["carlistmy"])
