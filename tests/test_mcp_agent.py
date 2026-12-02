import json
import time
import unittest
from importlib.util import find_spec
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError

if find_spec("mcp") is not None:
    from ai_service.model import agent, weather, web_search


@unittest.skipUnless(find_spec("mcp") is not None, "install the AI service requirements")
class MCPAgentTests(unittest.TestCase):
    def test_model_selects_and_combines_tools_with_conversation_history(self):
        history = [{"role": "user", "content": "我在重庆。"}, {"role": "assistant", "content": "行。"},
                   {"role": "user", "content": "那今天下午适合玩什么？"}]
        weather_source = {"title": "重庆天气", "url": "https://example.org/forecast"}
        venue_source = {"title": "场馆公告", "url": "https://example.org/venue", "snippet": "今日开放"}
        forecast = {"city": "重庆", "period": "12:00–17:00", "period_conditions": ["有雾"], "sources": [weather_source]}

        for mode in ("responses", "chat_completions"):
            with self.subTest(mode=mode):
                config = SimpleNamespace(api_format=mode, web_search_provider="auto", web_search_api_key="")
                rounds = []

                def call(call_id, name, arguments):
                    if mode == "responses":
                        return {"output": [{"type": "function_call", "call_id": call_id, "name": name,
                                            "arguments": json.dumps(arguments)}]}
                    return {"choices": [{"message": {"content": None, "tool_calls": [
                        {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}
                    ]}}]}

                def relay(cfg, path, payload, **kwargs):
                    rounds.append(payload)
                    messages = payload.get("input", payload.get("messages"))
                    if len(rounds) == 1:
                        self.assertIn(history[0], messages)
                        self.assertIn(history[-1], messages)
                        self.assertEqual(len(payload["tools"]), 2)
                        return call("weather_1", "get_weather", {"city": "重庆", "period": "afternoon"})
                    if len(rounds) == 2:
                        self.assertIn('"period_conditions": ["有雾"]', str(messages[-1]))
                        return call("search_1", "search_web", {"query": "重庆室内场馆 今天 开放"})
                    self.assertIn("今日开放", str(messages[-1]))
                    self.assertIn('"id": 2', str(messages[-1]))
                    text = "下午有雾 [1]，可以去已查到的室内场馆 [2]。"
                    if mode == "responses":
                        return {"output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}]}
                    return {"choices": [{"message": {"content": text}}]}

                with (patch.object(weather, "forecast", return_value=forecast) as forecast_call,
                      patch.object(web_search, "search", return_value=[venue_source]) as search_call):
                    result = agent.answer(config, "fixture", history, "test", relay)
                self.assertEqual(len(rounds), 3)
                forecast_call.assert_called_once_with("重庆", 0, "afternoon")
                search_call.assert_called_once_with("重庆室内场馆 今天 开放", "auto", "")
                self.assertEqual(result["web_sources"],
                                 [dict(weather_source, id=1), {"title": "场馆公告", "url": venue_source["url"], "id": 2}])

    def test_ordinary_text_relay_fallback_still_executes_real_mcp(self):
        config = SimpleNamespace(api_format="responses", web_search_provider="auto", web_search_api_key="")
        source = {"title": "官方公告", "url": "https://example.org/event", "snippet": "周日开放"}
        history = [{"role": "user", "content": "查活动开放时间"}]
        rounds = []

        def relay(cfg, path, payload, **kwargs):
            rounds.append(payload)
            if len(rounds) == 1:
                self.assertIn("tools", payload)
                raise HTTPError("https://example.invalid", 400, "fixture", {}, None)
            self.assertNotIn("tools", payload)
            if len(rounds) == 2:
                text = '{"calls":[{"name":"search_web","arguments":{"query":"活动公告"}}]}'
            else:
                self.assertIn("MCP 工具查询结果", payload["input"][-1]["content"])
                self.assertIn("周日开放", payload["input"][-1]["content"])
                text = '{"answer":"周日开放。[1]"}'
            return {"output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}]}

        with patch.object(web_search, "search", return_value=[source]) as search_call:
            result = agent.answer(config, "fixture", history, "test", relay)
        search_call.assert_called_once_with("活动公告", "auto", "")
        self.assertEqual(result["answer"], "周日开放。[1]")
        self.assertEqual(result["web_sources"][0]["url"], source["url"])

    def test_followup_reuses_recent_forecast_without_another_lookup(self):
        config = SimpleNamespace(api_format="responses", web_search_provider="auto", web_search_api_key="")
        history = [{"role": "user", "content": "重庆今天有雾吗？"}, {"role": "assistant", "content": "有雾。"},
                   {"role": "user", "content": "那我去动物园呢"}]
        source = {"title": "重庆预报", "url": "https://example.org/weather"}
        cached = {"name": "get_weather", "arguments": {"city": "重庆", "day_offset": 0, "period": "all"},
                  "fetched_at": int(time.time()), "result": {"city": "重庆", "condition": "有雾", "sources": [source]}}

        def relay(cfg, path, body, **kwargs):
            self.assertEqual(body["input"][-1], history[-1])
            self.assertIn("有雾", body["input"][-2]["content"])
            text = "动物园以户外为主，雾重时可以等能见度好些再去。[1]"
            return {"output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}]}

        with patch.object(weather, "forecast") as forecast:
            result = agent.answer(config, "fixture", history, "test", relay, [cached])
        forecast.assert_not_called()
        self.assertIn("动物园以户外为主", result["answer"])
        self.assertEqual(result["web_sources"], [dict(source, id=1)])
        self.assertEqual(result["web_evidence"][0]["fetched_at"], cached["fetched_at"])
        self.assertEqual(agent._recent_evidence([dict(cached, fetched_at=time.time() - 901)]), [])

    def test_strict_final_answer_retry_and_grounded_weather_fallback(self):
        config = SimpleNamespace(api_format="responses", web_search_provider="auto", web_search_api_key="")
        history = [{"role": "user", "content": "我在重庆，这会儿适合逛动物园吗？"}]
        forecast = {"city": "重庆", "date": "2026-11-29", "period": "12:00–17:00",
                    "period_conditions": ["有雾"], "precipitation_probability_percent": 0, "wind_kmh": 4.7,
                    "thunderstorm": False, "sources": [{"title": "预报", "url": "https://example.org/forecast"}]}
        for final_timeout in (False, True):
            with self.subTest(final_timeout=final_timeout):
                requests = []

                def relay(cfg, path, body, **kwargs):
                    requests.append(body)
                    if len(requests) == 1:
                        return {"output": [{"type": "function_call", "name": "get_weather", "call_id": "weather",
                                            "arguments": '{"city":"重庆","period":"afternoon"}'}]}
                    if len(requests) == 2:
                        raise TimeoutError()
                    self.assertNotIn("tools", body)
                    self.assertIn("有雾", body["input"][-2]["content"])
                    if final_timeout:
                        raise TimeoutError()
                    return {"output": [{"type": "message", "content": [
                        {"type": "output_text", "text": "如果雾重影响视线，动物园可以等雾散些再去。[1]"}]}]}

                with patch.object(weather, "forecast", return_value=forecast) as fetched:
                    result = agent.answer(config, "fixture", history, "test", relay)
                fetched.assert_called_once_with("重庆", 0, "afternoon")
                self.assertEqual(len(requests), 3)
                self.assertIn("能见度好些" if final_timeout else "动物园", result["answer"])
                self.assertEqual(result["web_sources"][0]["id"], 1)


if __name__ == "__main__":
    unittest.main()
