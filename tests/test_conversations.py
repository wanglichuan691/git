import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from ai_service.model import conversations as chat
from ai_service.model import state


class ConversationTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.db = Path(directory) / "conversations.sqlite3"
        self.enterContext(patch.object(state, "DB", self.db))

    def test_concurrent_creation_and_account_isolation(self):
        def create(_):
            try:
                return chat.create_conversation(42)["id"]
            except chat.ConversationError as error:
                self.assertEqual(error.status, 409)
                return None

        with ThreadPoolExecutor(max_workers=10) as executor:
            ids = [cid for cid in executor.map(create, range(10)) if cid is not None]
        self.assertEqual(len(ids), 5)
        self.assertEqual(len(set(ids)), 5)
        self.assertEqual(chat.list_conversations(43), [])
        for operation in (chat.get_conversation, chat.compact_conversation, chat.delete_conversation):
            with self.assertRaises(chat.ConversationError) as caught:
                operation(43, ids[0])
            self.assertEqual(caught.exception.status, 404)
        chat.delete_conversation(42, ids[0])
        self.assertNotIn(chat.create_conversation(42)["id"], ids)
        self.assertEqual(len(chat.list_conversations(42)), 5)

    def test_utf8_cap_and_compaction_keep_private_analysis_local(self):
        cid = chat.create_conversation(42)["id"]
        chat.append_turn(42, cid, "记住我的编号", "编号是 817", "model")
        chat.append_turn(42, cid, "分析资料", "只在本地的原始分析结果", "file")
        for i in range(10):
            chat.append_turn(42, cid, f"问题 {i}", "你" * 8000, "help")
        before = chat.get_conversation(42, cid)
        with self.assertRaises(chat.ConversationError):
            chat.append_turn(42, cid, "超出字节上限", "好" * 8000, "file")
        self.assertEqual(chat.get_conversation(42, cid), before)
        with sqlite3.connect(self.db) as db, self.assertRaises(sqlite3.IntegrityError):
            db.execute("UPDATE conversations SET context=?", ("字" * 100_000,))

        compacted = chat.compact_conversation(42, cid)
        self.assertLess(compacted["context_bytes"], before["context_bytes"])
        self.assertEqual(compacted["turns"], before["turns"][-6:])
        self.assertIn("编号是 817", compacted["summary"])
        self.assertIn("只在本地", compacted["local_summary"])
        history = chat.model_context(compacted, "我的编号是多少？")
        self.assertIn("编号是 817", str(history))
        self.assertNotIn("只在本地", str(history))
        self.assertEqual(history[-1]["content"], "我的编号是多少？")

    def test_model_selection_persists_and_is_scoped_to_owner(self):
        cid = chat.create_conversation(42)["id"]
        chat.select_model(42, cid, "saved-model")
        self.assertEqual(chat.get_conversation(42, cid)["model"], "saved-model")
        with self.assertRaises(chat.ConversationError) as caught:
            chat.select_model(43, cid, "other-model")
        self.assertEqual(caught.exception.status, 404)
        self.assertEqual(chat.get_conversation(42, cid)["model"], "saved-model")

    def test_clear_conversation_resets_messages_but_keeps_model_and_file(self):
        created = chat.create_conversation(42)
        cid = created["id"]
        chat.append_turn(42, cid, "你好", "回答", "model", model="demo")
        chat.select_file(42, cid, 15)
        before = chat.get_conversation(42, cid)
        cleared = chat.clear_conversation(42, cid)
        self.assertEqual(cleared["turns"], [])
        self.assertEqual(cleared["summary"], "")
        self.assertEqual(cleared["model"], "demo")
        self.assertEqual(cleared["file_id"], 15)
        self.assertEqual(cleared["revision"], before["revision"] + 1)
        with self.assertRaises(chat.ConversationError):
            chat.clear_conversation(43, cid)

    def test_model_reply_budget_and_stale_write(self):
        cid = chat.create_conversation(42)["id"]
        snapshot = chat.get_conversation(42, cid)
        chat.select_file(42, cid, 15)
        answer = chat.trim_model_answer('字"\n' * 3000)
        self.assertLessEqual(len(json.dumps(answer, ensure_ascii=False).encode()), 8194)
        result = chat.append_turn(42, cid, "你好", answer, "model", revision=snapshot["revision"], model="demo")
        self.assertEqual((result["model"], result["file_id"]), ("demo", 15))
        with self.assertRaises(chat.ConversationError):
            chat.append_turn(42, cid, "旧请求", "过期响应", "model", revision=snapshot["revision"])
        self.assertEqual(chat.get_conversation(42, cid)["turns"][0]["assistant"], answer)


if __name__ == "__main__":
    unittest.main()
