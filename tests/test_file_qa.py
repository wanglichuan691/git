import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_service.model import conversations, file_qa, state


class FileQuestionTests(unittest.TestCase):
    def test_retrieval_uses_chinese_and_numeric_ranges(self):
        unrelated = "\n".join(("洗涤和退货说明。" * 55 for _ in range(12)))
        size_chart = "男装尺码推荐：160–172cm、90–115斤，选 M。165–175cm、115–135斤，选 L。"
        passages = file_qa.retrieve(unrelated + "\n" + size_chart, "那我１７０的身高你不能推荐一下啊")
        self.assertEqual(len(passages), 1)
        self.assertLessEqual(passages[0]["line_start"], 13)
        self.assertEqual(passages[0]["line_end"], 13)
        self.assertIn("160–172cm", passages[0]["text"])
        self.assertIn("115–135斤", passages[0]["text"])

    def test_retrieval_caps_excerpt_and_requires_text(self):
        passages = file_qa.retrieve("\n".join(("合同保修期限" * 120 for _ in range(20))), "保修多久")
        self.assertEqual(len(passages), 3)
        self.assertLessEqual(sum(len(item["text"]) for item in passages), 1800)
        with self.assertRaises(file_qa.FileQuestionError):
            file_qa.retrieve(" \n\n", "能总结吗")

    def test_history_and_compaction_keep_each_document_separate(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(state, "DB", Path(folder) / "chat.db"):
            session = conversations.create_conversation(1)
            cid = session["id"]
            size = {"filename": "尺码.txt", "file_id": 17, "sources": [{"id": 1, "line_start": 1, "line_end": 4}]}
            quote = {"filename": "报价.txt", "file_id": 21, "sources": [{"id": 1, "line_start": 2, "line_end": 2}]}
            conversations.append_turn(1, cid, "我的身高是 170", "尺码需要体重" + "细节" * 300, "file_qa", document=size)
            conversations.append_turn(1, cid, "一件多少钱", "报价是 89 元" + "细节" * 300, "file_qa", document=quote)
            conversations.append_turn(1, cid, "公开聊天", "普通回答", "model")
            conversations.append_turn(1, cid, "本地分析", "保留在本机", "file")
            saved = conversations.get_conversation(1, cid)
            self.assertEqual(conversations.file_questions(saved, 17), ["我的身高是 170"])
            compacted = conversations.compact_conversation(1, cid)
            self.assertLess(compacted["context_bytes"], saved["context_bytes"])
            self.assertIn("17", compacted["file_summaries"])
            self.assertNotIn("尺码需要体重", str(conversations.model_context(compacted, "你好")))
            size_history = str(conversations.model_context(compacted, "我 105 斤", size))
            self.assertIn("我的身高是 170", size_history)
            self.assertNotIn("报价是 89 元", size_history)
            self.assertNotIn("保留在本机", size_history)
            quote_history = str(conversations.model_context(compacted, "可以打折吗", quote))
            self.assertIn("报价是 89 元", quote_history)
            self.assertNotIn("尺码需要体重", quote_history)


if __name__ == "__main__":
    unittest.main()
