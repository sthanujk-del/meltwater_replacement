import os

import pytest

DB = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DB, reason="needs TEST_DATABASE_URL")


@pytest.fixture()
def app(monkeypatch):
    os.environ["DATABASE_URL"] = DB
    from app import config
    monkeypatch.setattr(config, "DATABASE_URL", DB)
    from app import create_app
    from app.db import init_schema, x
    a = create_app()
    with a.app_context():
        init_schema()
        from app.queue import migrate
        migrate()
        from app import medialist
        medialist.seed()
        x("DELETE FROM pending_urls")
        x("DELETE FROM items WHERE url LIKE 'https://%%test-echo%%' OR url LIKE '%%junipersjournal.com/test%%' "
          "OR url LIKE '%%theedgemalaysia.com/node/test%%' OR url LIKE '%%carlist.my/test%%'")
    yield a


def test_canonical_strips_tracking_and_amp():
    from app.articles import canonical
    assert canonical("https://www.thestar.com.my/a/b/amp?utm_source=x&fbclid=1") == "https://thestar.com.my/a/b"
    assert canonical("https://m.paultan.org/x/?amp=1") == "https://paultan.org/x"


def test_google_news_links_never_queued(app):
    from app.articles import add_pending
    with app.app_context():
        assert add_pending("https://news.google.com/rss/articles/CBMiXYZ", "google_news") is False


def test_old_style_google_news_id_decodes():
    import base64

    from app.articles import decode_google_news
    raw = b"\x08\x13\x22" + bytes([40]) + b"https://paultan.org/2026/09/02/test-a/" + b"\xd2\x01\x00"
    gid = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    assert decode_google_news(f"https://news.google.com/rss/articles/{gid}?oc=5").startswith("https://paultan.org/2026/09/02/test-a/")


def test_fetch_direct_jina_and_paywall(app, monkeypatch):
    from app import articles, config
    long = "Zurich Malaysia chief executive Junior Cho said MediAsas is a positive step. " * 10
    calls = {"jina": 0}

    def fake_direct(url):
        if "carlist" in url:
            return {"title": "Carlist JS page", "text": "short"}, None
        return {"title": "Direct title", "text": long, "published": None}, None

    def fake_jina(url):
        calls["jina"] += 1
        return {"title": "Rendered", "text": "BMW i3 drive in Marseille. " * 30, "published": None}
    monkeypatch.setattr(articles, "direct_extract", fake_direct)
    monkeypatch.setattr(articles, "jina", fake_jina)
    monkeypatch.setattr(config, "JINA_API_KEY", "x")
    with app.app_context():
        from app.db import q1
        assert articles.add_pending("https://junipersjournal.com/test-zurich/", "serper", title="t", snippet="s")
        assert articles.add_pending("https://www.carlist.my/test-bmw-i3", "serper", title="t2")
        assert articles.add_pending("https://theedgemalaysia.com/node/test1", "serper", title="Edge title",
                                    snippet="Zurich's Junior Cho on MediAsas")
        res = articles.fetch_pending(limit=10)
        assert res["fetched"] == 3, res
        j = q1("SELECT * FROM items WHERE url='https://junipersjournal.com/test-zurich'")
        assert j["extraction_method"] == "direct" and j["word_count"] > 50 and j["outlet_id"]
        c = q1("SELECT * FROM items WHERE url='https://carlist.my/test-bmw-i3'")
        assert c["extraction_method"] == "jina" and calls["jina"] == 1
        e = q1("SELECT * FROM items WHERE url='https://theedgemalaysia.com/node/test1'")
        assert e["extraction_method"] == "direct" and e["paywall"] and "MediAsas" in e["body"]  # metered: public text kept
        # second time: already known, nothing queued
        assert articles.add_pending("https://junipersjournal.com/test-zurich/?utm_source=x", "rss") is False


def test_simhash_clusters_syndicated_copies(app):
    from app import articles
    body = ("Bernama KUALA LUMPUR: Zurich Malaysia today launched two new products to help Malaysians prepare for "
            "change, chief executive Junior Cho said at the launch event in the capital. ") * 6
    with app.app_context():
        from app.db import q1, x
        ids = []
        for i, b in enumerate([body, body + " Additional line.", "Completely different story about BMW iX3 pricing." * 10]):
            p = {"url": f"https://test-echo{i}.my/story", "outlet_id": None, "snippet": None, "title_hint": f"T{i}",
                 "published_hint": None, "source": "rss"}
            iid, _ = articles._insert(p, {"title": f"T{i}", "text": b}, "direct", None, None)
            ids.append(iid)
        c = [q1("SELECT story_cluster_id FROM items WHERE id=%s", (i,))["story_cluster_id"] for i in ids]
        assert c[0] == c[1] != c[2]
        x("DELETE FROM items WHERE id = ANY(%s)", (ids,))


def test_hard_paywall_is_snippet_only(app, monkeypatch):
    from app import articles
    monkeypatch.setattr(articles, "direct_extract", lambda u: (_ for _ in ()).throw(AssertionError("must not fetch")))
    with app.app_context():
        from app.db import q1, x
        articles.add_pending("https://www.malaysiakini.com/news/test-echo-1", "serper", title="Kini", snippet="Zurich snippet")
        articles.fetch_pending(limit=5)
        e = q1("SELECT * FROM items WHERE url='https://malaysiakini.com/news/test-echo-1'")
        assert e["extraction_method"] == "snippet_only" and e["paywall"] and e["body"] == "Zurich snippet"
        x("DELETE FROM items WHERE id=%s", (e["id"],))
