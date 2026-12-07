import io
import json
import unittest
from unittest.mock import patch

from ai_service.model import relay_stream


def stream(*events):
    return io.BytesIO("".join("data: " + (json.dumps(e, ensure_ascii=False) if isinstance(e, dict) else e) + "\n\n"
                             for e in events).encode())


class RelayStreamTests(unittest.TestCase):
    def test_incremental_decoder_keeps_utf8_split_across_network_chunks(self):
        visible = []
        response = stream({"choices": [{"delta": {"content": "你好🌲"}, "finish_reason": "stop"}]})
        decoder = relay_stream.Decoder("chat_completions", max_bytes=128*1024, on_delta=visible.append)
        for byte in response.getvalue():
            decoder.feed(bytes([byte]))
        self.assertEqual(decoder.result()["choices"][0]["message"]["content"], "你好🌲")
        self.assertEqual(visible, ["你好🌲"])

    def test_continuation_removes_repeated_boundary_without_losing_a_partial_line(self):
        prefix='```python\nprint(list(range('
        self.assertEqual(relay_stream.join_continuation(prefix,'6)))\n```'),prefix+'6)))\n```')
        self.assertEqual(relay_stream.join_continuation(prefix,'print(list(range(6)))\n```'),prefix+'6)))\n```')

    def test_reasoning_between_text_chunks_does_not_interrupt_a_live_stream(self):
        completed={"status":"completed","output":[{"type":"message","content":[{"type":"output_text","text":"完整答复"}]}]}
        text,reasoning=[],[]
        result=self.read(stream(
            {"type":"response.output_text.delta","delta":"完整"},
            *[{"type":"response.reasoning_summary_text.delta","delta":"private"} for _ in range(40)],
            {"type":"response.output_text.delta","delta":"答复"},
            {"type":"response.completed","response":completed}),on_delta=text.append,
            on_reasoning=lambda:reasoning.append(True))
        self.assertEqual(result,completed)
        self.assertEqual(text,["完整","答复"])
        self.assertEqual(reasoning,[True])

    def read(self, response, mode="responses", **kwargs):
        return relay_stream.read(response, mode, max_bytes=128*1024, **kwargs)

    def test_response_deltas_arrive_before_completion_and_reasoning_is_not_forwarded(self):
        text, reasoning = [], []
        completed={"status":"completed","output":[{"type":"message","content":[{"type":"output_text","text":"完整答复"}]}]}
        result=self.read(stream(
            {"type":"response.reasoning_summary_text.delta","delta":"私有分析文字"},
            {"type":"response.reasoning_summary_text.delta","delta":"更多私有分析"},
            {"type":"response.output_text.delta","delta":"完整"},
            {"type":"response.output_text.delta","delta":"答复"},
            {"type":"response.completed","response":completed}),
            on_delta=text.append,on_reasoning=lambda:reasoning.append(True))
        self.assertEqual(result,completed)
        self.assertEqual(text,["完整","答复"])
        self.assertEqual(reasoning,[True])

    def test_responses_keep_real_function_calls_from_completed_response(self):
        completed={"status":"completed","output":[{"type":"function_call","name":"search_web","call_id":"1",
                    "arguments":'{"query":"官方公告"}'}]}
        result=self.read(stream({"type":"response.completed","response":completed}))
        self.assertEqual(result,completed)

    def test_chat_format_reassembles_fragmented_function_arguments(self):
        def chunk(delta,finish=None):
            return {"choices":[{"index":0,"delta":delta,"finish_reason":finish}]}
        text=[]
        result=self.read(stream(
            chunk({"reasoning_content":"不会进入答复"}),
            chunk({"tool_calls":[{"index":0,"id":"call1","function":{"name":"search_web","arguments":'{"query":'}}]}),
            chunk({"tool_calls":[{"index":0,"function":{"arguments":'"官方公告"}'}}]}),
            chunk({},"tool_calls")),"chat_completions",on_delta=text.append)
        call=result["choices"][0]["message"]["tool_calls"][0]
        self.assertEqual(call["id"],"call1")
        self.assertEqual(json.loads(call["function"]["arguments"]),{"query":"官方公告"})
        self.assertEqual(text,[])

    def test_chat_content_ends_only_after_a_successful_finish_marker(self):
        result=self.read(stream(
            {"choices":[{"delta":{"content":"print("}}]},
            {"choices":[{"delta":{"content":"1)"},"finish_reason":"stop"}]}),"chat_completions")
        self.assertEqual(result["choices"][0]["message"]["content"],"print(1)")

    def test_incomplete_streams_do_not_turn_partial_code_into_success(self):
        cases=[
            ("responses",stream({"type":"response.output_text.delta","delta":"半段代码"})),
            ("responses",stream({"type":"response.incomplete","response":{"status":"incomplete"}})),
            ("chat_completions",stream({"choices":[{"delta":{"content":"半段代码"},"finish_reason":"length"}]})),
            ("responses",stream("[DONE]")),
        ]
        for mode,response in cases:
            with self.subTest(mode=mode),self.assertRaises(relay_stream.StreamError):
                self.read(response,mode)

    def test_sse_comments_multiline_events_limits_and_cancellation(self):
        data=b': keepalive\n\ndata: {"type":"response.completed",\ndata: "response":{"status":"completed","output":[]}}\n\n'
        self.assertEqual(self.read(io.BytesIO(data))["status"],"completed")
        with self.assertRaises(relay_stream.StreamError):
            relay_stream.read(io.BytesIO(b'data: '+b'x'*50),"responses",max_bytes=20)
        def cancel():
            raise RuntimeError("stopped")
        with self.assertRaisesRegex(RuntimeError,"stopped"):
            self.read(io.BytesIO(data),check=cancel)


if __name__=="__main__":
    unittest.main()
