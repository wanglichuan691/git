"""Exercise the real HTTP/SSE reader together with the agent lifecycle."""

import json
import os
import sys
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import patch

from ai_service import extractor
from ai_service.model import agent, model_policy, model_transport, relay_stream, web_search

with patch.dict(sys.modules, {"extractor": extractor}):
    from ai_service.model import chat


class ModelLifecycleTests(unittest.TestCase):
    def server(self, respond):
        class Handler(BaseHTTPRequestHandler):
            def do_POST(handler):
                body = json.loads(handler.rfile.read(int(handler.headers["Content-Length"])))
                handler.send_response(200)
                handler.send_header("Content-Type", "text/event-stream")
                handler.end_headers()

                def send(event):
                    handler.wfile.write(("data: " + json.dumps(event) + "\n\n").encode())
                    handler.wfile.flush()

                def wait_closed():
                    handler.connection.settimeout(2)
                    try:
                        return handler.rfile.read(1) == b""
                    except (TimeoutError, OSError):
                        return False

                send.wait_closed = wait_closed

                respond(handler.path, body, send)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.enterContext(patch.object(chat, "_api_base", return_value=f"http://127.0.0.1:{server.server_port}/v1"))
        return SimpleNamespace(api_url=f"http://127.0.0.1:{server.server_port}/v1", api_key="fixture",
                               api_format="responses", web_search_provider="auto", web_search_api_key="")

    def test_glm_native_sse_publishes_before_completion_without_exposing_reasoning(self):
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        requests, visible = [], []

        def respond(path, body, send):
            requests.append((path, body))
            send({"choices": [{"delta": {"reasoning_content": "private model text"}}]})
            send({"choices": [{"delta": {"content": "```python\nprint("}}]})
            started.set()
            release.wait(3)
            send({"choices": [{"delta": {"content": "1)\n```"}, "finish_reason": "stop"}]})

        config = self.server(respond)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(agent.answer, config, "glm-5.3-flash",
                                 [{"role": "user", "content": "帮我写 Python 代码"}], "test", chat._relay_json_async,
                                 allow_web=False, review=False, on_partial=visible.append)
            try:
                self.assertTrue(started.wait(2))
                # The server has not sent its terminal event yet.
                until = time.monotonic() + 1
                while not any(visible) and time.monotonic() < until:
                    time.sleep(.005)
                self.assertIn("print(", "".join(visible))
                self.assertFalse(future.done())
            finally:
                release.set()
            result = future.result(2)
        self.assertEqual(result["answer"], "```python\nprint(1)\n```")
        self.assertNotIn("private", "".join(visible))
        self.assertEqual(config.api_format, "responses")
        self.assertEqual(len(requests), 1)
        path, body = requests[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(body["thinking"], {"type": "enabled", "clear_thinking": False})
        self.assertEqual(body["reasoning_effort"], "low")

    def test_native_tool_stream_preserves_private_context_then_streams_the_final_answer(self):
        requests, visible = [], []

        def respond(path, body, send):
            requests.append(body)
            if len(requests) == 1:
                send({"choices": [{"delta": {"reasoning_content": "private tool context"}}]})
                send({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "q1", "function": {
                    "name": "search_web", "arguments": '{"query":'}}]}}]})
                send({"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {
                    "arguments": '"游戏官方"}'}}]}, "finish_reason": "tool_calls"}]})
            elif len(requests) == 2:
                send({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "q2", "function": {
                    "name": "read_webpage", "arguments": '{"url":"https://example.org/official"}'}}]},
                    "finish_reason": "tool_calls"}]})
            else:
                send({"choices": [{"delta": {"content": "官方资料"}}]})
                send({"choices": [{"delta": {"content": "。[1]"}, "finish_reason": "stop"}]})

        config = self.server(respond)
        source = {"title": "官方公告", "url": "https://example.org/official", "snippet": "已核实内容"}
        with (patch.object(web_search, "search", return_value=[source]),
              patch.object(web_search, "fetch", return_value={"text": "官方正文", "sources": [source]}),
              patch.object(agent, "_MAX_TOOL_CALLS", 2)):
            result = agent.answer(config, "glm-5.3-flash", [{"role": "user", "content": "查一下游戏出品方"}],
                                  "test", chat._relay_json_async, review=False, on_partial=visible.append)
        self.assertEqual(len(requests), 3)
        tool_frame = next(item for item in requests[1]["messages"] if item.get("tool_calls"))
        self.assertEqual(tool_frame["reasoning_content"], "private tool context")
        self.assertTrue(requests[0]["tool_stream"])
        self.assertIn("已核实内容", str(requests[1]["messages"]))
        self.assertNotIn("private tool context", json.dumps(result))
        self.assertEqual(result["web_sources"][0]["url"], source["url"])
        self.assertEqual("".join(visible), result["answer"])

    def test_absolute_deadline_does_not_restart_partial_output_or_accept_late_chunks(self):
        release = threading.Event()
        self.addCleanup(release.set)
        calls, callbacks, visible = [], [], []

        def relay(config, path, body, **kwargs):
            calls.append(body)
            callbacks.append(kwargs["on_delta"])
            kwargs["on_delta"]("partial code")
            release.wait(2)
            return {}

        config = SimpleNamespace(api_format="responses", web_search_provider="auto", web_search_api_key="")
        try:
            with self.assertRaisesRegex(agent.AgentError, "超时"):
                agent.answer(config, "glm-5.3-flash", [{"role": "user", "content": "帮我写代码"}], "test", relay,
                             review=False, allow_web=False, timeout_seconds=1.05, on_partial=visible.append)
            self.assertEqual(len(calls), 1)
            with self.assertRaises(model_transport.RequestCanceled):
                callbacks[0]("late text")
            self.assertEqual("".join(visible), "partial code")
        finally:
            release.set()

    def test_cancel_before_request_does_not_contact_the_model(self):
        canceled = threading.Event()
        canceled.set()
        calls = []

        async def run():
            return await model_transport.request(None, "/responses", {"stream": True},
                                                 lambda *a, **k: calls.append(a), 5, canceled=canceled)

        with self.assertRaises(model_transport.RequestCanceled):
            agent.anyio.run(run)
        self.assertEqual(calls, [])

    def test_async_partial_disconnect_continues_once_with_the_received_code(self):
        requests, visible = [], []
        prefix = "```python\nfor i in range(2):\n"
        suffix = "    print(i)\n```"

        def respond(path, body, send):
            requests.append(body)
            if len(requests) == 1:
                send({"choices": [{"delta": {"content": prefix}}]})
                # End the actual HTTP connection without a completion marker.
                return
            send({"choices": [{"delta": {"content": suffix}, "finish_reason": "stop"}]})

        config = self.server(respond)
        result = agent.answer(config, "glm-5.3-flash", [{"role": "user", "content": "帮我写 Python 代码"}],
                              "test", chat._relay_json_async, review=False, allow_web=False,
                              on_partial=visible.append)
        self.assertEqual(len(requests), 2)
        self.assertEqual(requests[1]["messages"][-2], {"role": "assistant", "content": prefix})
        self.assertEqual(result["answer"], prefix + suffix)
        self.assertEqual("".join(visible), result["answer"])

    def test_cancel_during_silent_reasoning_closes_the_socket_immediately(self):
        started, disconnected, canceled = threading.Event(), threading.Event(), threading.Event()
        requests = []

        def respond(path, body, send):
            requests.append(body)
            send({"choices": [{"delta": {"reasoning_content": "private"}}]})
            started.set()
            if send.wait_closed():
                disconnected.set()

        config = self.server(respond)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(agent.answer, config, "glm-5.3-flash",
                                 [{"role": "user", "content": "帮我写代码"}], "test", chat._relay_json_async,
                                 review=False, allow_web=False, canceled=canceled)
            self.assertTrue(started.wait(2))
            before = time.monotonic()
            canceled.set()
            with self.assertRaisesRegex(agent.AgentError, "停止"):
                future.result(1)
            self.assertLess(time.monotonic()-before, 1)
            self.assertTrue(disconnected.wait(1), "cancel left a live model socket behind")
        self.assertEqual(len(requests), 1)

    @unittest.skipUnless(os.environ.get("TINYDRIVE_LONG_IDLE_TEST") == "1", "enable the real 37-second silent SSE regression")
    def test_reasoning_then_37_seconds_without_bytes_completes_the_same_request(self):
        requests, visible = [], []

        def respond(path, body, send):
            requests.append(body)
            send({"choices": [{"delta": {"reasoning_content": "private"}}]})
            threading.Event().wait(37)
            send({"choices": [{"delta": {"content": "```python\nprint(1)\n```"}, "finish_reason": "stop"}]})

        config = self.server(respond)
        start = time.monotonic()
        result = agent.answer(config, "glm-5.3-flash", [{"role": "user", "content": "帮我写代码"}],
                              "test", chat._relay_json_async, review=False, allow_web=False,
                              timeout_seconds=45, on_partial=visible.append)
        self.assertGreaterEqual(time.monotonic()-start, 37)
        self.assertEqual(len(requests), 1)
        self.assertEqual(result["answer"], "```python\nprint(1)\n```")
        self.assertEqual("".join(visible), result["answer"])

    def test_deadline_during_silent_reasoning_closes_the_socket(self):
        disconnected = threading.Event()
        requests = []

        def respond(path, body, send):
            requests.append(body)
            send({"choices": [{"delta": {"reasoning_content": "private"}}]})
            if send.wait_closed():
                disconnected.set()

        config = self.server(respond)
        with self.assertRaisesRegex(agent.AgentError, "时限"):
            agent.answer(config, "glm-5.3-flash", [{"role": "user", "content": "帮我写代码"}],
                         "test", chat._relay_json_async, review=False, allow_web=False, timeout_seconds=1.2)
        self.assertTrue(disconnected.wait(1))
        self.assertEqual(len(requests), 1)

    def test_explicit_model_override_keeps_responses_and_other_models_keep_global_setting(self):
        config = SimpleNamespace(api_format="responses", model_options={
            "glm-5.3-flash": {"api_format": "responses", "thinking": "enabled"}})
        self.assertEqual(model_policy.resolve_config(config, "glm-5.3-flash").api_format, "responses")
        self.assertEqual(model_policy.resolve_config(config, "another-model").api_format, "responses")
        self.assertEqual(model_policy.resolve_config(config, "glm-5.4").api_format, "chat_completions")

    def test_malformed_stream_is_not_treated_as_a_recoverable_disconnect(self):
        calls = []

        def relay(config, path, body, **kwargs):
            calls.append(body)
            kwargs["on_delta"]("partial")
            raise relay_stream.StreamError("invalid JSON")

        config = SimpleNamespace(api_format="responses", web_search_provider="auto", web_search_api_key="")
        with self.assertRaises(relay_stream.StreamError):
            agent.answer(config, "glm-5.3-flash", [{"role": "user", "content": "帮我写代码"}], "test", relay,
                         allow_web=False, review=False)
        self.assertEqual(len(calls), 1)

    def test_continuation_and_repeated_objection_restore_the_substantive_task(self):
        for followup in ("继续", "还是超时了", "我就是让你去查查，你的结果不对"):
            with self.subTest(followup=followup):
                turn = model_policy.resolve_turn("glm-5.3-flash", [
                    {"role": "user", "content": "帮我写一个动态旋转并且包含闪烁星光的五彩圣诞树的代码，用python编写"},
                    {"role": "assistant", "content": "draft"},
                    {"role": "user", "content": "我就是让你去查查，你的结果不对"},
                    {"role": "assistant", "content": "draft"},
                    {"role": "user", "content": followup}], allow_web=True)
                self.assertTrue(turn.code)
                self.assertEqual(turn.timeout_seconds, 240)
                self.assertIn("圣诞树", turn.query)


if __name__ == "__main__":
    unittest.main()
