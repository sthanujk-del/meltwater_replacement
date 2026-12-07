"""Thin psycopg helpers. One connection per request (serverless-friendly);
use Neon's pooled connection string in DATABASE_URL on Vercel."""
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from . import config

_local_conn = None


def connect():
    if not config.DATABASE_URL:
        raise RuntimeError("DATABASE_URL is not set")
    return psycopg.connect(config.DATABASE_URL, autocommit=True, row_factory=dict_row,
                           prepare_threshold=None)


def get_conn():
    """Request-scoped connection when inside Flask, else a module-level one (jobs, scripts)."""
    try:
        from flask import g, has_app_context
        if has_app_context():
            if "db" not in g or g.db.closed:
                g.db = connect()
            return g.db
    except ImportError:  # pragma: no cover
        pass
    global _local_conn
    if _local_conn is None or _local_conn.closed:
        _local_conn = connect()
    return _local_conn


def close_conn(_exc=None):
    try:
        from flask import g
        db = g.pop("db", None)
        if db is not None:
            db.close()
    except RuntimeError:
        pass


def q(sql, params=None):
    with get_conn().cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall() if cur.description else []


def q1(sql, params=None):
    rows = q(sql, params)
    return rows[0] if rows else None


def x(sql, params=None):
    with get_conn().cursor() as cur:
        cur.execute(sql, params)
        return cur.rowcount


@contextmanager
def transaction():
    conn = get_conn()
    with conn.transaction():
        yield conn


def init_schema():
    sql = (Path(__file__).parent / "schema.sql").read_text()
    with get_conn().cursor() as cur:
        cur.execute(sql)
