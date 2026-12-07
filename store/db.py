"""Connection pool. Carried over from 05-project/db.py, including its lesson:
psycopg needs autocommit=True in the pool kwargs or nothing is ever committed
and no error is raised."""
from __future__ import annotations

import os
import pathlib

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

DEFAULT_URL = "postgresql:///agents_platform"
POOL_KWARGS = {"autocommit": True, "row_factory": dict_row, "prepare_threshold": None}
_pool: ConnectionPool | None = None


def pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        url = os.environ.get("PLATFORM_DATABASE_URL", DEFAULT_URL)
        _pool = ConnectionPool(url, kwargs=POOL_KWARGS, min_size=1, max_size=8, open=True)
    return _pool


def setup() -> None:
    sql = (pathlib.Path(__file__).parent / "schema.sql").read_text()
    with pool().connection() as conn:
        conn.execute(sql)


def q(sql: str, *args) -> list[dict]:
    with pool().connection() as conn:
        cur = conn.execute(sql, args)
        return cur.fetchall() if cur.description else []


def one(sql: str, *args) -> dict | None:
    rows = q(sql, *args)
    return rows[0] if rows else None
