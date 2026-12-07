import os

import pytest

DB = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DB, reason="needs TEST_DATABASE_URL")


@pytest.fixture()
def app():
    os.environ["DATABASE_URL"] = DB
    os.environ["CRON_SECRET"] = "s3cret"
    import importlib
    from app import config
    importlib.reload(config)
    from app import create_app
    from app.db import init_schema, x
    a = create_app()
    with a.app_context():
        init_schema()
        from app.queue import migrate
        migrate()
        x("DELETE FROM jobs")
    yield a


def test_tick_auth(app):
    c = app.test_client()
    assert c.get("/api/jobs/tick").status_code == 401
    assert c.post("/api/jobs/tick", headers={"Authorization": "Bearer s3cret"}).status_code == 200
    assert c.get("/api/jobs/tick?secret=s3cret").status_code == 200


def test_dummy_job_and_retry(app):
    from app.db import q1, x
    from app.queue import enqueue, tick
    with app.app_context():
        enqueue("noop", {"a": 1}, dedupe_key="t:noop")
        assert enqueue("noop", {"a": 1}, dedupe_key="t:noop") is None  # dedupe
        enqueue("fail_test", {}, dedupe_key="t:fail")
        tick(budget_s=5, schedule=False)
        assert q1("SELECT status FROM jobs WHERE dedupe_key='t:noop'")["status"] == "done"
        j = q1("SELECT * FROM jobs WHERE dedupe_key='t:fail'")
        assert j["status"] == "queued" and j["attempts"] == 1 and "deliberate" in j["last_error"]
        for _ in range(2):  # force the retries due now
            x("UPDATE jobs SET run_after=now() WHERE dedupe_key='t:fail'")
            tick(budget_s=5, schedule=False)
        j = q1("SELECT * FROM jobs WHERE dedupe_key='t:fail'")
        assert j["status"] == "failed" and j["attempts"] == 3


def test_stuck_jobs_requeued(app):
    from app.db import q1, x
    from app.queue import enqueue, tick
    with app.app_context():
        enqueue("noop", {}, dedupe_key="t:stuck")
        x("UPDATE jobs SET status='running', locked_at=now() - interval '6 minutes' WHERE dedupe_key='t:stuck'")
        tick(budget_s=5, schedule=False)
        assert q1("SELECT status FROM jobs WHERE dedupe_key='t:stuck'")["status"] == "done"
