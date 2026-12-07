import os

import pytest

DB = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DB, reason="needs TEST_DATABASE_URL")


class R:
    def __init__(self, data=None, content=b"", code=200, headers=None):
        self._d, self.content, self.status_code = data, content, code
        self.headers = headers or {}
        self.text = str(data)

    def json(self):
        return self._d

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


@pytest.fixture()
def app(monkeypatch):
    os.environ["DATABASE_URL"] = DB
    from app import config
    monkeypatch.setattr(config, "DATABASE_URL", DB)
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", None)
    monkeypatch.setenv("APIFY_TOKEN", "t")
    monkeypatch.setenv("BLOB_READ_WRITE_TOKEN", "blob-test")
    for k in ("GOOGLE_OAUTH_REFRESH_TOKEN", "GOOGLE_SERVICE_ACCOUNT_JSON"):
        monkeypatch.delenv(k, raising=False)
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
        x("DELETE FROM apify_runs WHERE run_id='test-story'")
        x("DELETE FROM items WHERE url LIKE '%%instagram.com/stories/carlistmy/STORYTEST%%'")
    yield a


def test_story_captured_stored_and_viewable(app, monkeypatch):
    import httpx

    from app import apify, stories
    from app.db import q1
    puts = []
    monkeypatch.setattr(httpx, "post", lambda url, **k: R({"data": {"id": "test-story", "status": "RUNNING",
                                                                      "defaultDatasetId": "d"}}, code=201))

    def get(url, **k):
        if "actor-runs" in url:
            return R({"data": {"status": "SUCCEEDED", "usageTotalUsd": 0.02, "defaultDatasetId": "d"}})
        if "datasets" in url:
            return R([{"storyId": "STORYTEST1", "username": "carlistmy", "mediaUrl": "https://cdn.example/s.jpg",
                       "takenAt": "2026-12-07T10:00:00Z"}])
        return R(content=b"\xff\xd8jpegbytes", headers={"content-type": "image/jpeg"})

    def put(url, **k):
        puts.append(url)
        return R({"url": "https://store.public.blob.vercel-storage.com/x.jpg"})

    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(httpx, "put", put)
    with app.app_context():
        r = stories.capture()
        assert r["run_id"] == "test-story"
        out = apify.ingest_run("test-story")
        assert out["new"] == 1
        it = q1("SELECT * FROM items WHERE url LIKE '%%STORYTEST1%%'")
        assert it["source_type"] == "story" and it["outlet_id"] and it["storage_url"] == f"/stories/file/{it['id']}"
        assert "/Stories/2026-12-07/" in puts[0] and puts[0].endswith(".jpg")
        c = app.test_client()
        assert c.get(it["storage_url"]).status_code == 302
        assert c.get("/stories").status_code == 200
        # irrelevant → item deleted → file purged
        dels = []
        monkeypatch.setattr(httpx, "post", lambda url, **k: dels.append(url) or R({}))
        from app.db import x
        x("DELETE FROM items WHERE id=%s", (it["id"],))
        assert stories.purge()["deleted"] >= 1 and dels[0].endswith("/delete")
