"""SQLite storage shared by AI conversations and model access."""

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

DB = Path(os.environ.get("CHAT_DB_PATH", "/chat-state/conversations.sqlite3"))


@contextmanager
def connect(schema, *, write=False, migrate=None):
    DB.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(DB, os.O_CREAT | os.O_RDWR, 0o600)
    os.close(fd)
    conn = sqlite3.connect(DB, timeout=1)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute(schema)
        if migrate is not None:
            migrate(conn)
            conn.commit()
        if write:
            conn.execute("BEGIN IMMEDIATE")
        with conn:
            yield conn
    finally:
        conn.close()
