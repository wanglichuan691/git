"""Account grants and rate limiting for AI access codes."""

import hmac
import time

from . import state

_FAILURE_LIMIT = 5
_WINDOW_SECONDS = 15 * 60
_SCHEMA = """
    CREATE TABLE IF NOT EXISTS model_access (
        owner_id INTEGER PRIMARY KEY,
        code_digest BLOB,
        failures INTEGER NOT NULL DEFAULT 0,
        retry_window_ends INTEGER NOT NULL DEFAULT 0
    )
"""


def _matches(row, code_digest):
    return (row is not None and row["code_digest"] is not None
            and hmac.compare_digest(row["code_digest"], code_digest))


def has_grant(owner_id, code_digest):
    with state.connect(_SCHEMA) as conn:
        row = conn.execute("SELECT code_digest FROM model_access WHERE owner_id=?", (owner_id,)).fetchone()
        return _matches(row, code_digest)


def redeem(owner_id, submitted_digest, code_digest):
    with state.connect(_SCHEMA, write=True) as conn:
        row = conn.execute("SELECT * FROM model_access WHERE owner_id=?", (owner_id,)).fetchone()
        if _matches(row, code_digest):
            return "enabled"
        now = int(time.time())
        in_window = row is not None and row["retry_window_ends"] > now
        failures = row["failures"] if in_window else 0
        if failures >= _FAILURE_LIMIT:
            return "limited"
        if hmac.compare_digest(submitted_digest, code_digest):
            conn.execute("""
                INSERT INTO model_access(owner_id, code_digest) VALUES (?, ?)
                ON CONFLICT(owner_id) DO UPDATE
                    SET code_digest=excluded.code_digest, failures=0, retry_window_ends=0
            """, (owner_id, code_digest))
            return "enabled"
        ends = row["retry_window_ends"] if in_window else now + _WINDOW_SECONDS
        conn.execute("""
            INSERT INTO model_access(owner_id, failures, retry_window_ends) VALUES (?, ?, ?)
            ON CONFLICT(owner_id) DO UPDATE
                SET failures=excluded.failures, retry_window_ends=excluded.retry_window_ends
        """, (owner_id, failures + 1, ends))
        return "invalid"
