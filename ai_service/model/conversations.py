"""Durable, account-scoped customer support conversations."""

import json

from . import state

MAX_CONVERSATIONS = 5
CONTEXT_LIMIT = 256 * 1024
_REPLY_BYTES = 8192
_EMPTY = {"turns": [], "summary": "", "local_summary": ""}
_RELAY_KINDS = ("model", "help", "clock", "web")
_SCHEMA = """
    CREATE TABLE IF NOT EXISTS conversations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        owner_id INTEGER NOT NULL,
        slot INTEGER NOT NULL CHECK (slot BETWEEN 1 AND 5),
        title TEXT NOT NULL DEFAULT '新对话',
        model TEXT NOT NULL DEFAULT '',
        file_id INTEGER,
        context TEXT NOT NULL CHECK (length(CAST(context AS BLOB)) <= 262144),
        revision INTEGER NOT NULL DEFAULT 0,
        updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
        UNIQUE (owner_id, slot)
    )
"""


class ConversationError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _encode(context):
    return json.dumps(context, ensure_ascii=False, separators=(",", ":"))


def _connection(write=False):
    return state.connect(_SCHEMA, write=write)


def _find(conn, owner_id, conversation_id):
    row = conn.execute("SELECT * FROM conversations WHERE id=? AND owner_id=?",
                       (conversation_id, owner_id)).fetchone()
    if row is None:
        raise ConversationError(404, "找不到该会话。")
    return row


def _describe(row, include_context=False):
    context = json.loads(row["context"])
    result = {key: row[key] for key in ("id", "title", "model", "file_id", "revision", "updated_at")}
    result.update(context_bytes=len(row["context"].encode()), context_limit=CONTEXT_LIMIT,
                  turn_count=len(context["turns"]))
    if include_context:
        result.update(context)
    return result


def list_conversations(owner_id):
    with _connection() as conn:
        return [_describe(row) for row in conn.execute(
            "SELECT * FROM conversations WHERE owner_id=? ORDER BY updated_at DESC, id DESC", (owner_id,)
        )]


def create_conversation(owner_id):
    with _connection(write=True) as conn:
        used = {row[0] for row in conn.execute("SELECT slot FROM conversations WHERE owner_id=?", (owner_id,))}
        slot = next((i for i in range(1, MAX_CONVERSATIONS + 1) if i not in used), None)
        if slot is None:
            raise ConversationError(409, "最多保留 5 个会话。请删除一个旧会话后再新建。")
        cursor = conn.execute("INSERT INTO conversations(owner_id, slot, context) VALUES(?,?,?)",
                              (owner_id, slot, _encode(_EMPTY)))
        return _describe(_find(conn, owner_id, cursor.lastrowid), include_context=True)


def get_conversation(owner_id, conversation_id):
    with _connection() as conn:
        return _describe(_find(conn, owner_id, conversation_id), include_context=True)


def delete_conversation(owner_id, conversation_id):
    with _connection(write=True) as conn:
        _find(conn, owner_id, conversation_id)
        conn.execute("DELETE FROM conversations WHERE id=? AND owner_id=?", (conversation_id, owner_id))


def select_file(owner_id, conversation_id, file_id):
    with _connection(write=True) as conn:
        _find(conn, owner_id, conversation_id)
        conn.execute("UPDATE conversations SET file_id=? WHERE id=? AND owner_id=?",
                     (file_id, conversation_id, owner_id))


def select_model(owner_id, conversation_id, model):
    with _connection(write=True) as conn:
        _find(conn, owner_id, conversation_id)
        conn.execute("UPDATE conversations SET model=? WHERE id=? AND owner_id=?",
                     (model, conversation_id, owner_id))


def _size_ok(context):
    if len(_encode(context).encode()) > CONTEXT_LIMIT:
        raise ConversationError(409, "会话已达到 256 KiB 上下文上限，请先压缩上下文。")


def _turn(question, answer, kind, document=None, web_sources=None, activity=None):
    turn = {"user": question, "assistant": answer, "kind": kind}
    if document is not None:
        turn["document"] = document
    if web_sources is not None:
        turn["web_sources"] = web_sources
    if activity is not None:
        turn["activity"] = activity
    return turn


def append_turn(owner_id, conversation_id, question, answer, kind, *,
                revision=None, model=None, document=None, web_sources=None, web_evidence=None, activity=None):
    with _connection(write=True) as conn:
        row = _find(conn, owner_id, conversation_id)
        if revision is not None and row["revision"] != revision:
            raise ConversationError(409, "会话在等待回复时已更新，请重新提问。")
        context = json.loads(row["context"])
        title = row["title"] if context["turns"] else question.splitlines()[0][:36]
        context["turns"].append(_turn(question, answer, kind, document, web_sources, activity))
        if web_evidence is not None:
            if web_evidence:
                context["web_evidence"] = web_evidence
            else:
                context.pop("web_evidence", None)
        if "web_evidence" in context and len(_encode(context).encode()) > CONTEXT_LIMIT:
            context.pop("web_evidence", None)
        _size_ok(context)
        conn.execute("""
            UPDATE conversations SET title=?, model=?, context=?, revision=revision+1,
                updated_at=strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE id=? AND owner_id=?
        """, (title, model if model is not None else row["model"], _encode(context), conversation_id, owner_id))
        return _describe(_find(conn, owner_id, conversation_id))


def _file_turns(conversation, file_id):
    return [turn for turn in conversation["turns"]
            if turn["kind"] == "file_qa" and turn["document"]["file_id"] == file_id]


def file_questions(conversation, file_id):
    return [turn["user"] for turn in _file_turns(conversation, file_id)[-2:]]


def model_context(conversation, question, document=None, *, web_sources=None):
    # Reserve room for a model answer before paying for an upstream request.
    kind = "file_qa" if document is not None else "web" if web_sources is not None else "model"
    turn = _turn(question, " " * _REPLY_BYTES, kind, document, web_sources)
    context = {key: conversation[key] for key in ("summary", "local_summary", "file_summaries") if key in conversation}
    context["turns"] = [*conversation["turns"], turn]
    _size_ok(context)
    if document is None:
        summary = conversation["summary"]
        turns = [turn for turn in conversation["turns"] if turn["kind"] in _RELAY_KINDS]
    else:
        file_id = document["file_id"]
        summary = conversation.get("file_summaries", {}).get(str(file_id), {}).get("summary", "")
        turns = _file_turns(conversation, file_id)
    history = []
    if summary:
        history.extend(({"role": "user", "content": "请参考本会话早期问答的存档摘要，再回答我的最新问题。"},
                        {"role": "assistant", "content": summary}))
    for saved in turns:
        history.extend(({"role": "user", "content": saved["user"]},
                        {"role": "assistant", "content": saved["assistant"]}))
    return [*history, {"role": "user", "content": question}]


def trim_model_answer(answer):
    if len(_encode(answer).encode()) <= _REPLY_BYTES + 2:
        return answer
    low, high = 0, len(answer)
    while low < high:
        middle = (low + high + 1) // 2
        if len(_encode(answer[:middle] + "…").encode()) <= _REPLY_BYTES + 2:
            low = middle
        else:
            high = middle - 1
    return answer[:low] + "…"


def _summarize(existing, turns):
    notes = existing.splitlines()
    for turn in turns:
        question = " ".join(turn["user"].split())[:100]
        answer = " ".join(turn["assistant"].split())[:180]
        notes.append(f"问 {question}　答 {answer}")
    notes = list(dict.fromkeys(notes))
    if len(notes) > 15:
        notes = [*notes[:3], *notes[-12:]]
    return "\n".join(notes)


def _summarize_files(existing, turns):
    groups = {}
    for turn in turns:
        if turn["kind"] == "file_qa":
            file_id = str(turn["document"]["file_id"])
            groups.setdefault(file_id, []).append(turn)
    summaries = dict(existing)
    for file_id, group in groups.items():
        prior = summaries.pop(file_id, {})
        summaries[file_id] = {
            "filename": group[-1]["document"]["filename"],
            "summary": _summarize(prior.get("summary", ""), group),
        }
    return dict(list(summaries.items())[-8:])


def clear_conversation(owner_id, conversation_id):
    with _connection(write=True) as conn:
        _find(conn, owner_id, conversation_id)
        conn.execute("""
            UPDATE conversations SET context=?, revision=revision+1,
                updated_at=strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE id=? AND owner_id=?
        """, (_encode(_EMPTY), conversation_id, owner_id))
        return _describe(_find(conn, owner_id, conversation_id), include_context=True)


def compact_conversation(owner_id, conversation_id):
    with _connection(write=True) as conn:
        row = _find(conn, owner_id, conversation_id)
        context = json.loads(row["context"])
        turns = context["turns"]
        if len(turns) < 2:
            return _describe(row, include_context=True)
        keep = min(6, max(1, len(turns) // 2))
        older = turns[:-keep]
        compacted = {
            "summary": _summarize(context["summary"], (t for t in older if t["kind"] in _RELAY_KINDS)),
            "local_summary": _summarize(context["local_summary"], (t for t in older if t["kind"] == "file")),
            "turns": turns[-keep:],
        }
        file_summaries = _summarize_files(context.get("file_summaries", {}), older)
        if file_summaries:
            compacted["file_summaries"] = file_summaries
        encoded = _encode(compacted)
        if len(encoded.encode()) >= len(row["context"].encode()):
            return _describe(row, include_context=True)
        _size_ok(compacted)
        conn.execute("""
            UPDATE conversations SET context=?, revision=revision+1,
                updated_at=strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE id=? AND owner_id=?
        """, (encoded, conversation_id, owner_id))
        return _describe(_find(conn, owner_id, conversation_id), include_context=True)
