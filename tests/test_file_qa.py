import json
import sys
import tempfile
import unittest
from hashlib import sha256
from importlib.util import find_spec
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from ai_service import extractor
from ai_service.model import conversations, embeddings, file_qa, state


class FileQuestionTests(unittest.TestCase):
    def setUp(self):
        file_qa._VECTOR_CACHE.clear()
        self.addCleanup(file_qa._VECTOR_CACHE.clear)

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

    def test_embedding_retrieval_finds_synonyms_and_caches_document_vectors(self):
        text = "\n".join((
            "食堂早餐六点开始供应。" * 30,
            "本店支持七日内退换货，需要保留购买凭证。" * 20,
            "宠物用品的存放注意事项。" * 30,
            "电子设备充电和保养说明。" * 30,
            "旅行行李打包建议。" * 30,
        ))
        calls = []

        def embed(texts):
            calls.append(texts)
            vectors = []
            for value in texts:
                if "售后" in value:
                    vectors.append([1.0, 0.0])
                elif "退换货" in value:
                    vectors.append([0.95, 0.05])
                else:
                    vectors.append([0.0, 1.0])
            return vectors

        passages = file_qa.retrieve(text, "售后怎么处理", embed=embed, cache_key=("relay", "model"))
        self.assertTrue(any("退换货" in passage["text"] for passage in passages))
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(calls[0]), 6)

        calls.clear()
        file_qa.retrieve(text, "售后怎么处理", embed=embed, cache_key=("relay", "model"))
        self.assertEqual(calls, [["售后怎么处理"]])

    def test_hybrid_retrieval_preserves_numeric_evidence(self):
        unrelated = "\n".join(("洗涤和退货说明。" * 55 for _ in range(12)))
        size_chart = "男装尺码推荐：160–172cm、90–115斤，选 M。165–175cm、115–135斤，选 L。"
        passages = file_qa.retrieve(
            unrelated + "\n" + size_chart,
            "那我１７０的身高你不能推荐一下啊",
            embed=lambda texts: [[1.0, 0.0] for _ in texts],
            cache_key=("relay", "numeric"),
        )
        self.assertTrue(any("160–172cm" in passage["text"] for passage in passages))

    def test_embedding_client_batches_in_parallel_and_orders_responses(self):
        config = SimpleNamespace(embedding_model="embedding-fixture")
        calls = []
        barrier = Barrier(2)

        def relay(received_config, path, payload, **kwargs):
            self.assertIs(received_config, config)
            calls.append((path, payload, kwargs))
            barrier.wait(timeout=2)
            rows = [{"index": index, "embedding": [float(index), 1.0]}
                    for index, _ in enumerate(payload["input"])]
            return {"data": list(reversed(rows))}

        vectors = embeddings.embed(config, [f"文本 {index}" for index in range(33)], relay)
        self.assertEqual(len(vectors), 33)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][0], "/embeddings")
        self.assertEqual(calls[0][1]["model"], "embedding-fixture")
        self.assertEqual(calls[1][1]["input"], ["文本 32"])
        self.assertEqual(vectors[32], [0.0, 1.0])

    def test_embedding_timeout_identifies_the_vector_endpoint(self):
        config = SimpleNamespace(embedding_model="embedding-fixture")

        def relay(*args, **kwargs):
            raise TimeoutError

        with self.assertRaisesRegex(embeddings.EmbeddingError, "向量接口响应超时"):
            embeddings.embed(config, ["文本"], relay)

    @unittest.skipUnless(find_spec("mcp") is not None, "install the AI service requirements")
    def test_file_context_extracts_and_retrieves_with_configured_embeddings(self):
        with patch.dict(sys.modules, {"extractor": extractor}):
            from ai_service.model import chat

        text = "\n".join((
            "食堂早餐六点开始供应。" * 30,
            "本店支持七日内退换货，需要保留购买凭证。" * 20,
            "宠物用品的存放注意事项。" * 30,
        ))
        digest = sha256(text.encode()).hexdigest()
        config = SimpleNamespace(
            embedding_model="embedding-fixture",
            api_url="https://relay.example.com/v1",
            api_key="fixture",
        )
        document = {"id": 7, "filename": "guide.txt", "sha256": digest}

        def relay(_, path, payload, **kwargs):
            self.assertEqual(path, "/embeddings")
            rows = []
            for index, value in enumerate(payload["input"]):
                if "售后" in value:
                    vector = [1.0, 0.0]
                elif "退换货" in value:
                    vector = [0.95, 0.05]
                else:
                    vector = [0.0, 1.0]
                rows.append({"index": index, "embedding": vector})
            return {"data": rows}

        with tempfile.TemporaryDirectory() as folder:
            Path(folder, digest).write_text(text, encoding="utf-8")
            with (patch.object(chat, "_BLOB_DIR", Path(folder)),
                  patch.object(chat, "_relay_json", side_effect=relay)):
                reference, passages = chat._file_context(config, document, {"turns": []}, "售后怎么处理")

        self.assertTrue(any("退换货" in passage["text"] for passage in passages))
        self.assertEqual(reference["file_id"], 7)
        self.assertEqual(len(reference["sources"]), len(passages))

    @unittest.skipUnless(find_spec("mcp") is not None, "install the AI service requirements")
    def test_file_answer_uses_extended_model_timeout(self):
        with patch.dict(sys.modules, {"extractor": extractor}):
            from ai_service.model import chat

        config = SimpleNamespace(api_format="chat_completions")
        history = [{"role": "user", "content": "总结文件"}]
        passages = [{"id": 1, "text": "文件原文"}]
        response = {"choices": [{"message": {"content": "摘要"}}]}
        with patch.object(chat, "_relay_json", return_value=response) as relay:
            self.assertEqual(chat._complete(config, "fixture", history, passages), {"answer": "摘要"})
        self.assertEqual(relay.call_args.kwargs["timeout"], 60)

    @unittest.skipUnless(find_spec("mcp") is not None, "install the AI service requirements")
    def test_file_answer_passes_text_through_review_and_repair(self):
        with patch.dict(sys.modules, {"extractor": extractor}):
            from ai_service.model import chat
        reference = {"file_id": 7, "filename": "guide.txt", "sources": [{"id": 1, "line_start": 1, "line_end": 1}]}
        passages = [{"id": 1, "line_start": 1, "line_end": 1, "text": "项目代号：青松"}]
        for repair in ("rewrite", "targeted_search"):
            with self.subTest(repair=repair):
                reviews = iter([
                    {"pass": False, "issues": [{"obligation_id": "a", "type": "missing", "message": "请补充代号"}], "repair": repair},
                    {"pass": True, "issues": [], "repair": "rewrite"},
                ])
                def relay(*args, **kwargs):
                    return {"choices": [{"message": {"content": json.dumps(next(reviews))}}]}
                with (patch.object(chat, "_file_context", return_value=(reference, passages)),
                      patch.object(chat.conversations, "model_context", return_value=[{"role":"user", "content":"代号是什么"}]),
                      patch.object(chat, "_complete", side_effect=[{"answer":"初稿"}, {"answer":"项目代号是青松。[1]"}]),
                      patch.object(chat, "_relay_json_async", side_effect=relay)):
                    result = chat._answer_file(SimpleNamespace(api_format="chat_completions"), "fixture", "代号是什么", {}, {})
                self.assertEqual(result["answer"], "项目代号是青松。[1]")
                self.assertEqual(result["document"], reference)

    @unittest.skipUnless(find_spec("mcp") is not None, "install the AI service requirements")
    def test_file_review_can_target_reretrieval_and_review_again(self):
        from ai_service.model import agent, taskflow

        config = SimpleNamespace(api_format="responses")
        plan = taskflow.create_plan("总结文件", file_attached=True)
        reference = {"file_id": 7, "filename": "guide.txt", "sources": [{"id": 1, "line_start": 1, "line_end": 2}]}
        records = [{
            "name": "file", "arguments": {"file_id": 7},
            "result": {"document": reference},
            "evidence": [{"source_id": "s1", "title": "guide.txt", "url": None,
                          "excerpt": "文件原文", "published_at": None, "updated_at": None,
                          "fetched_at": "2026-12-05T00:00:00+00:00", "relevance_to": ["a"], "lines": [1, 2]}],
        }]
        calls = []

        def relay(cfg, path, body, **kwargs):
            calls.append(body)
            if len(calls) == 1:
                text = json.dumps({"pass": False, "repair": "targeted_search", "issues": [
                    {"obligation_id": "a", "type": "missing", "message": "缺少关键结论"},
                ]}, ensure_ascii=False)
            else:
                text = '{"pass":true,"issues":[],"repair":"rewrite"}'
            return {"output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}]}

        def rewrite(verdict, current_records):
            self.fail("有重检索目标时不应仅改写")

        def research(verdict, current_records):
            self.assertEqual(verdict["repair"], "targeted_search")
            return "文件的关键结论是……[1]", current_records

        result = agent.review_file_answer(
            config, "fixture", [{"role": "user", "content": "总结文件"}], "test",
            plan, "草稿", records, relay, rewrite, research,
        )
        self.assertEqual(result["answer"], "文件的关键结论是……[1]")
        self.assertEqual(len(calls), 2)

    @unittest.skipUnless(find_spec("mcp") is not None, "install the AI service requirements")
    def test_relay_keeps_credentials_isolated_between_requests(self):
        with patch.dict(sys.modules, {"extractor": extractor}):
            from ai_service.model import chat

        credentials = []
        def respond(request):
            credentials.append(request.headers["Authorization"])
            return httpx.Response(200, json={"data": []})

        client = httpx.AsyncClient
        def make_client(**kwargs):
            return client(transport=httpx.MockTransport(respond), **kwargs)

        with patch.object(chat.relay_http.httpx, "AsyncClient", side_effect=make_client):
            for key in ("account-a", "account-b"):
                config = SimpleNamespace(api_url="https://relay.example.com/v1", api_key=key)
                self.assertEqual(chat._relay_json(config, "/models"), {"data": []})
        self.assertEqual(credentials, ["Bearer account-a", "Bearer account-b"])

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
