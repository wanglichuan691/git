"""Account-scoped durable memories for companion chat."""

import re
import unicodedata
from collections import OrderedDict
from datetime import datetime, timezone
from threading import Lock
from uuid import uuid4

from . import state

MAX_MEMORIES = 50
_RECALL_LIMIT = 8
_VIEW_LIMIT = 128
CATEGORIES = ("preference", "profile", "topic")
_SOURCES = ("explicit", "inferred")
_WORDS = re.compile(r"[a-z]+|\d+(?:\.\d+)?|[\u3400-\u9fff]+")
_STOPWORDS = {"请问", "告诉", "怎么", "如何", "什么", "这个", "那个", "一下", "记得", "喜欢", "我们", "自己",
              "今天", "现在", "目前", "真的", "可以", "怎么", "为什么"}
_SAVE_EXPLICIT = re.compile(r"记住|记一下|帮我记|别忘|不要忘记|下次接着|继续这个话题")
_SAVE_DURABLE = re.compile(r"(?:我|咱)(?:真的|特别|非常|最)?(?:喜欢|不喜欢|讨厌|偏爱|常用|习惯)|我的(?:生日|城市|职业|工作|名字)")
_MANAGE = re.compile(r"记忆|记得什么|你知道我|修改|改成|忘掉|忘记|删除|第\s*\d+\s*条")
_RECALL = re.compile(r"记忆|记得|你知道我|上次|之前|接着|继续|偏好|推荐|喜欢")
_SCHEMA = """
    CREATE TABLE IF NOT EXISTS memories (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        owner_id INTEGER NOT NULL,
        category TEXT NOT NULL CHECK (category IN ('preference', 'profile', 'topic')),
        content TEXT NOT NULL CHECK (length(content) BETWEEN 2 AND 160),
        normalized TEXT NOT NULL,
        source TEXT NOT NULL DEFAULT 'explicit',
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
        updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
        last_mentioned_at TEXT,
        UNIQUE (owner_id, normalized)
    )
"""
_VIEWS = OrderedDict()
_VIEW_LOCK = Lock()


class MemoryError(Exception):
    pass


def _migrate(conn):
    columns = {row[1] for row in conn.execute("PRAGMA table_info(memories)")}
    if "source" not in columns:
        conn.execute("ALTER TABLE memories ADD COLUMN source TEXT NOT NULL DEFAULT 'explicit'")
    if "last_mentioned_at" not in columns:
        conn.execute("ALTER TABLE memories ADD COLUMN last_mentioned_at TEXT")
    conn.execute("UPDATE memories SET last_mentioned_at=COALESCE(last_mentioned_at, updated_at, created_at)")


def _connection(write=False):
    return state.connect(_SCHEMA, write=write, migrate=_migrate)


def _content(value):
    if not isinstance(value, str):
        raise MemoryError("记忆内容无效。")
    value = " ".join(value.split())
    if not 2 <= len(value) <= 160:
        raise MemoryError("每条记忆需要 2 至 160 个字符。")
    return value


def _category(value):
    if value not in CATEGORIES:
        raise MemoryError("记忆类型无效。")
    return value


def _describe(row):
    return {key: row[key] for key in (
        "id", "category", "content", "source", "created_at", "updated_at", "last_mentioned_at",
    )}


def _get(conn, owner_id, memory_id):
    row = conn.execute("SELECT * FROM memories WHERE id=? AND owner_id=?", (memory_id, owner_id)).fetchone()
    if row is None:
        raise MemoryError("找不到这条记忆，请重新查看记忆列表。")
    return row


def _terms(value):
    words = set()
    for word in _WORDS.findall(unicodedata.normalize("NFKC", value).casefold()):
        if "\u3400" <= word[0] <= "\u9fff":
            words.update(word[index:index + 2] for index in range(len(word) - 1))
        else:
            words.add(word)
    return words - _STOPWORDS


def _age_days(value, now):
    try:
        mentioned = datetime.strptime(value, "%Y-%m-%dT%H:%M:%fZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return 3650
    return max(0, (now - mentioned).total_seconds() / 86400)


def _invalidate_owner(owner_id):
    with _VIEW_LOCK:
        for key in [key for key in _VIEWS if key[0] == owner_id]:
            del _VIEWS[key]


def can_save(question):
    return bool(_SAVE_EXPLICIT.search(question) or _SAVE_DURABLE.search(question))


def can_manage(question):
    return bool(_MANAGE.search(question))


def list_memories(owner_id, limit=MAX_MEMORIES):
    with _connection() as conn:
        rows = conn.execute(
            "SELECT * FROM memories WHERE owner_id=? ORDER BY updated_at DESC, id DESC LIMIT ?",
            (owner_id, limit),
        ).fetchall()
    return [_describe(row) for row in rows]


def context(owner_id, query=""):
    now = datetime.now(timezone.utc)
    terms = _terms(query)
    with _connection(write=True) as conn:
        rows = conn.execute("SELECT * FROM memories WHERE owner_id=?", (owner_id,)).fetchall()
        relevant = bool(terms) and any(terms & _terms(row["normalized"]) for row in rows)
        if not _RECALL.search(query) and not relevant:
            return []

        def rank(row):
            content = row["normalized"]
            overlap = len(terms & _terms(content)) if terms else 0
            phrase = 3 if terms and content in unicodedata.normalize("NFKC", query).casefold() else 0
            recency = max(0.0, 2.0 - _age_days(row["last_mentioned_at"], now) / 30)
            explicit = 2.0 if row["source"] == "explicit" else 0.0
            return overlap * 5 + phrase + recency + explicit

        selected = sorted(rows, key=lambda row: (-rank(row), -row["id"]))[:_RECALL_LIMIT]
        ids = [row["id"] for row in selected]
        if ids:
            conn.execute(
                f"UPDATE memories SET last_mentioned_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') "
                f"WHERE owner_id=? AND id IN ({','.join('?' for _ in ids)})",
                (owner_id, *ids),
            )
        return [_describe(row) for row in selected]


def show(owner_id):
    items = list_memories(owner_id)
    view_id = uuid4().hex
    with _VIEW_LOCK:
        _VIEWS[(owner_id, view_id)] = {index: item["id"] for index, item in enumerate(items, 1)}
        while len(_VIEWS) > _VIEW_LIMIT:
            _VIEWS.popitem(last=False)
    return {"view_id": view_id, "memories": [dict(item, ref=index) for index, item in enumerate(items, 1)],
            "count": len(items)}


def _resolve(owner_id, view_id, ref):
    if not isinstance(view_id, str) or type(ref) is not int:
        raise MemoryError("记忆列表或编号无效，请重新查看记忆。")
    with _VIEW_LOCK:
        view = _VIEWS.get((owner_id, view_id))
        memory_id = view.get(ref) if view is not None else None
    if memory_id is None:
        raise MemoryError("这份记忆列表已过期，请先重新查看记忆再操作。")
    return memory_id


def add(owner_id, category, content, *, source="explicit"):
    category, content = _category(category), _content(content)
    if source not in _SOURCES:
        raise MemoryError("记忆来源无效。")
    normalized = unicodedata.normalize("NFKC", content).casefold()
    with _connection(write=True) as conn:
        existing = conn.execute(
            "SELECT * FROM memories WHERE owner_id=? AND normalized=?", (owner_id, normalized),
        ).fetchone()
        if existing is not None:
            return {"status": "existing", "memory": _describe(existing)}
        count = conn.execute("SELECT count(*) FROM memories WHERE owner_id=?", (owner_id,)).fetchone()[0]
        if count >= MAX_MEMORIES:
            raise MemoryError("记忆已达到 50 条上限，请先修改或删除旧记忆。")
        cursor = conn.execute(
            "INSERT INTO memories(owner_id, category, content, normalized, source, last_mentioned_at) "
            "VALUES(?,?,?,?,?,strftime('%Y-%m-%dT%H:%M:%fZ','now'))",
            (owner_id, category, content, normalized, source),
        )
        result = {"status": "saved", "memory": _describe(_get(conn, owner_id, cursor.lastrowid))}
    _invalidate_owner(owner_id)
    return result


def update(owner_id, memory_id, content, category=None):
    content = _content(content)
    normalized = unicodedata.normalize("NFKC", content).casefold()
    with _connection(write=True) as conn:
        row = _get(conn, owner_id, memory_id)
        category = row["category"] if category is None else _category(category)
        duplicate = conn.execute(
            "SELECT id FROM memories WHERE owner_id=? AND normalized=? AND id<>?",
            (owner_id, normalized, memory_id),
        ).fetchone()
        if duplicate is not None:
            raise MemoryError("已经有一条相同内容的记忆。")
        conn.execute(
            "UPDATE memories SET category=?, content=?, normalized=?, source='explicit', "
            "updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'), "
            "last_mentioned_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=? AND owner_id=?",
            (category, content, normalized, memory_id, owner_id),
        )
        result = {"status": "updated", "memory": _describe(_get(conn, owner_id, memory_id))}
    _invalidate_owner(owner_id)
    return result


def update_view(owner_id, view_id, ref, content, category=None):
    return update(owner_id, _resolve(owner_id, view_id, ref), content, category)


def delete(owner_id, memory_id):
    with _connection(write=True) as conn:
        row = _get(conn, owner_id, memory_id)
        conn.execute("DELETE FROM memories WHERE id=? AND owner_id=?", (memory_id, owner_id))
        result = {"status": "deleted", "memory": _describe(row)}
    _invalidate_owner(owner_id)
    return result


def delete_view(owner_id, view_id, ref):
    return delete(owner_id, _resolve(owner_id, view_id, ref))
