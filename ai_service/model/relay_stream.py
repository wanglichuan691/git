"""Read bounded SSE responses without forwarding private reasoning text."""

import json


class StreamError(ValueError):
    pass


class IncompleteStream(StreamError):
    """A valid stream ended before its successful completion marker."""


def join_continuation(prefix, suffix):
    if suffix.startswith(prefix):
        return suffix
    # A relay/model may repeat the last line at the continuation boundary.
    for size in range(min(len(prefix), len(suffix), 4000), 9, -1):
        if prefix.endswith(suffix[:size]):
            return prefix + suffix[size:]
    if prefix.count("```") % 2 and suffix.startswith("```python\n"):
        suffix = suffix[len("```python\n"):]
    return prefix + suffix


class Decoder:
    """Incremental SSE parsing shared by synchronous and async readers."""

    def __init__(self, api_format, *, max_bytes, on_delta=None, on_reasoning=None, check=None):
        self.api_format = api_format
        self.max_bytes = max_bytes
        self.on_delta = on_delta
        self.on_reasoning = on_reasoning
        self.check = check
        self.total = 0
        self.buffer = b""
        self.data = []
        self.content = []
        self.private_reasoning = []
        self.calls = {}
        self.reasoning_seen = False
        self.completed = None
        self.finished = False

    def feed(self, chunk):
        if self.check:
            self.check()
        self.total += len(chunk)
        if self.total > 8 * 1024 * 1024:
            raise StreamError("模型流式响应过长，请缩小问题范围。")
        self.buffer += chunk
        while b"\n" in self.buffer and not self.finished:
            line, self.buffer = self.buffer.split(b"\n", 1)
            self._line(line)
        if not self.finished and len(self.buffer) > self.max_bytes:
            raise StreamError("模型流式响应过长，请缩小问题范围。")

    def _line(self, raw):
        if self.check:
            self.check()
        if len(raw) > self.max_bytes:
            raise StreamError("模型流式响应过长，请缩小问题范围。")
        try:
            line = raw.decode("utf-8").rstrip("\r")
        except UnicodeError as exc:
            raise StreamError("模型流式响应编码无效，请重试。") from exc
        if not line:
            if self.data:
                self._dispatch()
                self.data = []
        elif line.startswith("data:"):
            self.data.append(line[5:].lstrip(" "))

    def _dispatch(self):
        raw = "\n".join(self.data)
        if raw == "[DONE]":
            return
        try:
            event = json.loads(raw)
        except (ValueError, TypeError) as exc:
            raise StreamError("模型返回的流式数据无效，请重试。") from exc
        if not isinstance(event, dict):
            raise StreamError("模型返回的流式数据无效，请重试。")
        kind = event.get("type", "")
        if kind == "response.incomplete":
            raise IncompleteStream("模型回复未完整生成，请重试。")
        if kind in ("error", "response.failed") or event.get("error"):
            raise StreamError("模型未能完成本次回复，请重试。")
        delta = ""
        reasoning = False
        if self.api_format == "responses":
            if kind == "response.completed":
                self.completed = event.get("response")
                self.finished = True
            elif kind == "response.output_text.delta":
                delta = event.get("delta", "")
            elif kind.startswith("response.reasoning") and kind.endswith(".delta"):
                reasoning = True
        else:
            for choice in event.get("choices", []):
                if choice.get("index", 0) != 0:
                    continue
                part = choice.get("delta", {})
                delta = part.get("content") or ""
                reasoning = bool(part.get("reasoning_content"))
                if reasoning:
                    if not isinstance(part["reasoning_content"], str):
                        raise StreamError("模型返回的推理数据格式无效，请重试。")
                    self.private_reasoning.append(part["reasoning_content"])
                for call in part.get("tool_calls") or []:
                    index = call["index"]
                    item = self.calls.setdefault(index, {"id":"", "type":"function", "function":{"name":"", "arguments":""}})
                    if call.get("id"):
                        item["id"] = call["id"]
                    for key in ("name", "arguments"):
                        item["function"][key] += call.get("function", {}).get(key) or ""
                finish = choice.get("finish_reason")
                if finish:
                    if finish not in ("stop", "tool_calls"):
                        raise IncompleteStream("模型回复未完整生成，请缩小问题范围后重试。")
                    self.finished = True
        if reasoning and not self.reasoning_seen:
            self.reasoning_seen = True
            if self.on_reasoning:
                self.on_reasoning()
        if delta:
            if not isinstance(delta, str):
                raise StreamError("模型返回的流式文本无效，请重试。")
            self.content.append(delta)
            if self.on_delta:
                self.on_delta(delta)

    def result(self):
        if not self.finished and self.buffer:
            self._line(self.buffer)
            self.buffer = b""
        if not self.finished and self.data:
            self._dispatch()
            self.data = []
        if not self.finished:
            raise IncompleteStream("模型连接提前结束，未收到完整答复，请重试。")
        if self.api_format == "responses":
            if not isinstance(self.completed, dict) or self.completed.get("status") != "completed":
                raise StreamError("模型未返回完整答复，请重试。")
            result = self.completed
        else:
            message = {"content":"".join(self.content)}
            if self.calls:
                message["tool_calls"] = [self.calls[index] for index in sorted(self.calls)]
                # Provider context for this turn only; never a UI delta.
                if self.private_reasoning:
                    message["reasoning_content"] = "".join(self.private_reasoning)
            result = {"choices":[{"message":message}]}
        if len(json.dumps(result, ensure_ascii=False).encode()) > self.max_bytes:
            raise StreamError("模型回复过长，请缩小问题范围。")
        return result


def read(response, api_format, *, max_bytes, on_delta=None, on_reasoning=None, check=None):
    decoder = Decoder(api_format, max_bytes=max_bytes, on_delta=on_delta, on_reasoning=on_reasoning, check=check)
    while not decoder.finished:
        if check:
            check()
        line = response.readline(max_bytes + 1)
        if not line:
            break
        decoder.feed(line)
    return decoder.result()
