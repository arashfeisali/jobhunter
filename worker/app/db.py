import os
from contextlib import contextmanager
import psycopg
from psycopg.rows import dict_row

DSN = os.environ.get("DATABASE_URL", "postgresql://jobhunter:jobhunter@jobhunter-db:5432/jobhunter")
# daily limits and "today" follow your time zone, not the server's
_OPTS = {"options": f"-c timezone={os.environ['TZ']}"} if os.environ.get("TZ") else {}


@contextmanager
def conn():
    with psycopg.connect(DSN, row_factory=dict_row, **_OPTS) as c:
        yield c


def q(sql, params=()):
    with conn() as c:
        cur = c.execute(sql, params or None)
        return cur.fetchall() if cur.description else []


def q1(sql, params=()):
    rows = q(sql, params)
    return rows[0] if rows else None


def val(sql, params=()):
    r = q1(sql, params)
    return next(iter(r.values())) if r else None


@contextmanager
def lock(key):
    """Session-level advisory lock held for the duration of the block. Yields False if another process has it."""
    with psycopg.connect(DSN, autocommit=True, **_OPTS) as c:
        got = c.execute("SELECT pg_try_advisory_lock(%s)", (key,)).fetchone()[0]
        try:
            yield got
        finally:
            if got:
                c.execute("SELECT pg_advisory_unlock(%s)", (key,))
