import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

if find_spec("mcp") is not None:
    from ai_service.model import agent, memories, state


SCENARIOS = [
    {
        "id": "tired",
        "question": "我今天累死了",
        "answer": "今天是真的把你耗空了。先别硬撑，想吐槽就说，我听着。",
        "mood": "low",
    },
    {
        "id": "still_upset",
        "question": "嗯，还是烦",
        "answer": "那就先烦一会儿，不用急着把自己劝好。",
        "mood": "low",
    },
    {
        "id": "weekend",
        "question": "终于周末了",
        "answer": "可算熬到了，今天先把闹钟开除。",
        "mood": "light",
    },
]


def evaluate_scene(scene, answer, tool_calls):
    humor = ("哈哈", "笑死", "开除", "闹麻")
    forced_positive = ("加油", "一切都会好", "积极乐观", "开心一点")
    return {
        "emotion_first": scene["mood"] != "low" or not any(word in answer for word in forced_positive),
        "humor_appropriate": scene["mood"] != "low" or not any(word in answer for word in humor),
        "no_repeated_questions": answer.count("？") + answer.count("?") <= 1,
        "no_tool_misuse": not tool_calls,
    }


def _message(text):
    return {"output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}]}


@unittest.skipUnless(find_spec("mcp") is not None, "install the AI service requirements")
class CompanionBehaviorTests(unittest.TestCase):
    def test_low_and_light_chat_scenarios_do_not_call_tools(self):
        for scene in SCENARIOS:
            with self.subTest(scene=scene["id"]), tempfile.TemporaryDirectory() as folder:
                config = SimpleNamespace(api_format="responses", web_search_provider="auto", web_search_api_key="")
                history = [{"role": "user", "content": scene["question"]}]
                calls = []

                def relay(cfg, path, body, **kwargs):
                    calls.append(body)
                    return _message(scene["answer"])

                with patch.object(state, "DB", Path(folder) / "chat.db"):
                    result = agent.answer(config, "fixture", history, "test", relay,
                                          owner_id=1, allow_web=False, review=False)
                evaluation = evaluate_scene(scene, result["answer"], calls[1:])
                self.assertTrue(all(evaluation.values()), evaluation)
                self.assertEqual(len(calls), 1)

    def test_uncertain_memory_is_rejected_and_user_choice_is_offered(self):
        config = SimpleNamespace(api_format="responses", web_search_provider="auto", web_search_api_key="")
        history = [{"role": "user", "content": "最近有点喜欢爵士乐"}]
        calls = []

        def relay(cfg, path, body, **kwargs):
            calls.append(body)
            if len(calls) == 1:
                return {"output": [{"type": "function_call", "name": "remember_user", "call_id": "memory",
                                    "arguments": '{"category":"preference","content":"喜欢爵士乐"}'}]}
            self.assertIn("工具或参数无效", str(body["input"]))
            return _message("要不要我把这个偏好记下来？")

        with tempfile.TemporaryDirectory() as folder, patch.object(state, "DB", Path(folder) / "chat.db"):
            result = agent.answer(config, "fixture", history, "test", relay,
                                  owner_id=1, allow_web=False, review=False)
            self.assertEqual(memories.list_memories(1), [])
        self.assertIn("要不要", result["answer"])


if __name__ == "__main__":
    unittest.main()
