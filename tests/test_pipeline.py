"""Integration tests against a real Postgres. Run with TEST_DATABASE_URL set (a throwaway database)."""
import os

import pytest

from app.ingest.common import is_malaysian, normalise_url, title_key

DB = os.environ.get("TEST_DATABASE_URL")


def test_url_normalisation_and_malaysian_sources():
    a = normalise_url("https://www.thestar.com.my/news/2026/12/07/bmw/?utm_source=fb&id=3")
    b = normalise_url("http://thestar.com.my/news/2026/12/07/bmw?id=3")
    assert a == b
    assert is_malaysian("https://paultan.org/2026/12/07/x") and is_malaysian("https://foo.com.my/a")
    assert not is_malaysian("https://www.reuters.com/a")
    assert title_key("BMW iX3 launched - The Star") == title_key("BMW iX3 launched")


@pytest.fixture(scope="module")
def db():
    if not DB:
        pytest.skip("TEST_DATABASE_URL not set")
    os.environ["DATABASE_URL"] = DB
    from app import config
    config.DATABASE_URL = DB
    from app.db import init_schema, x
    init_schema()
    x("""TRUNCATE accounts, items, spend_log, source_health, job_runs, daily_counts, ai_briefs, triage_decisions,
         rejected_fingerprints, social_snapshots RESTART IDENTITY CASCADE""")
    from app.seed import seed
    seed(with_samples=True)
    yield


def test_seed_matches_and_noise_excluded(db):
    from app.db import q1
    n = q1("SELECT count(*) AS n FROM matches m JOIN items i ON i.id=m.item_id WHERE i.title LIKE '%%Zurich Airport%%'")
    assert n["n"] == 0
    assert q1("SELECT count(*) AS n FROM matches")["n"] > 20


def test_irrelevant_deletes_item_and_fingerprints(db):
    from app import ai, matching
    from app.db import q1
    row = q1("""SELECT m.item_id, m.account_id, i.url_hash FROM matches m JOIN items i ON i.id=m.item_id
                LEFT JOIN ai_verdicts v ON v.item_id=m.item_id AND v.account_id=m.account_id
                WHERE v.verdict='relevant' LIMIT 1""")
    ai.apply_verdict(row["item_id"], row["account_id"], "irrelevant", "test", "neutral", [], "test")
    assert q1("SELECT 1 FROM items WHERE id=%s", (row["item_id"],)) is None
    assert q1("SELECT 1 FROM rejected_fingerprints WHERE url_hash=%s", (row["url_hash"],))
    matching.rematch_all()  # never re-matched


def test_spend_guard_refuses_over_cap(db):
    from app import spend
    spend.record("serper", 290, 0, "test")
    spend.guard("serper", 10)
    with pytest.raises(spend.SpendCapExceeded):
        spend.guard("serper", 11)
    with pytest.raises(spend.SpendCapExceeded):  # Bright Data is disabled in v3
        spend.guard("brightdata", 1)


def test_search_save_diff(db):
    from app import matching
    from app.db import q1
    s = q1("SELECT id, query_text FROM searches WHERE name='Company' AND account_id=(SELECT id FROM accounts WHERE slug='zurich')")
    base = matching.current_matches(s["id"])
    res, hits = matching.evaluate(s["query_text"].split("NOT\n(")[0], None)
    assert res.ok and len(hits - base) >= 5
