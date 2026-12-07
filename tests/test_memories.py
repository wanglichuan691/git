import sqlite3
import sys
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ai_service import extractor
from ai_service.model import memories, state


class MemoryTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(state, "DB", Path(directory) / "chat.db"))
        memories._VIEWS.clear()
        self.addCleanup(memories._VIEWS.clear)

    def test_crud_is_scoped_to_the_account(self):
        saved = memories.add(1, "preference", "喜欢科幻小说")["memory"]
        self.assertEqual(memories.add(1, "preference", "喜欢科幻小说")["status"], "existing")
        self.assertEqual(memories.list_memories(2), [])

        updated = memories.update(1, saved["id"], "喜欢硬科幻和太空歌剧")["memory"]
        self.assertEqual(updated["category"], "preference")
        self.assertEqual(memories.context(1, "我喜欢什么")[0]["content"], "喜欢硬科幻和太空歌剧")
        with self.assertRaises(memories.MemoryError):
            memories.update(2, saved["id"], "其他账号不能修改")

        memories.delete(1, saved["id"])
        self.assertEqual(memories.list_memories(1), [])
        with self.assertRaises(memories.MemoryError):
            memories.delete(1, saved["id"])

    def test_existing_memory_table_is_migrated_with_source_and_time(self):
        with sqlite3.connect(state.DB) as conn:
            conn.execute("""CREATE TABLE memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_id INTEGER NOT NULL,
                category TEXT NOT NULL,
                content TEXT NOT NULL,
                normalized TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT '2026-01-01T00:00:00.000Z',
                updated_at TEXT NOT NULL DEFAULT '2026-01-01T00:00:00.000Z',
                UNIQUE(owner_id, normalized)
            )""")
            conn.execute("INSERT INTO memories(owner_id, category, content, normalized) VALUES(1, 'topic', '旧记忆', '旧记忆')")
        item = memories.list_memories(1)[0]
        self.assertEqual(item["source"], "explicit")
        self.assertEqual(item["last_mentioned_at"], "2026-01-01T00:00:00.000Z")

    @unittest.skipUnless(find_spec("mcp") is not None, "install the AI service requirements")
    def test_plain_chat_uses_memory_tools_without_extra_review_or_web(self):
        with patch.dict(sys.modules, {"extractor": extractor}):
            from ai_service.model import chat

        config = SimpleNamespace(api_url="https://relay.example.com/v1", api_key="fixture")
        saved = {"id": 3, "revision": 2}
        history = [{"role": "user", "content": "记住我喜欢硬科幻"}]
        payload = {"owner_id": 7, "username": "user", "chat": {
            "conversation_id": "3", "model": "fixture", "message": history[0]["content"],
        }}
        with (patch.object(chat, "_chat_config", return_value=config),
              patch.object(chat, "_catalogs", {chat._catalog_key(config): {"fixture"}}),
              patch.object(chat.conversations, "get_conversation", return_value=saved),
              patch.object(chat.conversations, "model_context", return_value=history),
              patch.object(chat.conversations, "select_model"),
              patch.object(chat.conversations, "append_turn", return_value={"id": 3}),
              patch.object(chat.agent, "answer", return_value={
                  "answer": "记住了", "web_sources": [], "web_evidence": [],
              }) as answer,
              patch.object(chat, "_queue", side_effect=lambda owner, kind, work, **kwargs: work())):
            result = chat.create_chat(payload, "service-token")
        self.assertEqual(result["answer"], "记住了")
        self.assertEqual(answer.call_args.kwargs["owner_id"], 7)
        self.assertFalse(answer.call_args.kwargs["allow_web"])
        self.assertFalse(answer.call_args.kwargs["review"])

    def test_memory_validation_and_context_limit(self):
        with self.assertRaises(memories.MemoryError):
            memories.add(1, "secret", "不该出现的类型")
        with self.assertRaises(memories.MemoryError):
            memories.add(1, "profile", " ")
        for index in range(25):
            memories.add(1, "topic", f"聊到一半的话题 {index}")
        self.assertEqual(len(memories.list_memories(1)), 25)
        self.assertEqual(len(memories.context(1, "继续上次话题")), 8)
        self.assertEqual(memories.context(1, "继续上次话题")[0]["content"], "聊到一半的话题 24")

    def test_memory_write_and_recall_require_relevant_user_intent(self):
        self.assertTrue(memories.can_save("记住我喜欢科幻"))
        self.assertTrue(memories.can_save("我喜欢硬科幻"))
        self.assertFalse(memories.can_save("最近有点喜欢爵士乐"))
        self.assertFalse(memories.can_manage("我今天累死了"))
        memories.add(1, "topic", "上次讨论周末爬山")
        self.assertEqual(memories.context(1, "我今天累死了"), [])
        self.assertTrue(memories.context(1, "接着上次的话题"))

    def test_relevant_long_term_memory_outranks_recent_unrelated_topics(self):
        memories.add(1, "preference", "喜欢硬科幻和太空歌剧", source="explicit")
        for index in range(12):
            memories.add(1, "topic", f"最近聊到的日常话题 {index}")
        recalled = memories.context(1, "周末想读科幻小说，有什么推荐？")
        self.assertEqual(recalled[0]["content"], "喜欢硬科幻和太空歌剧")
        self.assertEqual(recalled[0]["source"], "explicit")
        self.assertLessEqual(len(recalled), 8)

    def test_view_references_are_stable_and_expire_after_mutation(self):
        first = memories.add(1, "preference", "喜欢科幻")["memory"]
        second = memories.add(1, "topic", "正在讨论周末安排")["memory"]
        view = memories.show(1)
        self.assertEqual(view["memories"][0]["ref"], 1)
        self.assertEqual(view["memories"][0]["id"], second["id"])
        memories.update_view(1, view["view_id"], 1, "正在讨论周末爬山")
        self.assertEqual(memories.list_memories(1)[0]["content"], "正在讨论周末爬山")
        with self.assertRaises(memories.MemoryError):
            memories.delete_view(1, view["view_id"], 2)
        fresh = memories.show(1)
        memories.delete_view(1, fresh["view_id"], 2)
        remaining = memories.list_memories(1)
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0]["id"], second["id"])
        with self.assertRaises(memories.MemoryError):
            memories.delete_view(2, fresh["view_id"], 1)
        self.assertEqual(first["source"], "explicit")


if __name__ == "__main__":
    unittest.main()
