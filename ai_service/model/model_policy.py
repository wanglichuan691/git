"""Resolve a turn once, independently of the agent's execution stages."""

from copy import copy
from dataclasses import dataclass
import re

from . import taskflow


def is_glm(model):
    return isinstance(model, str) and bool(re.search(r"(?:^|/)glm-5\.[34](?:-|$)", model, re.I))


@dataclass(frozen=True)
class Turn:
    query: str
    recheck: bool
    code: bool
    timeout_seconds: float


def resolve_turn(model, history, *, allow_web=False):
    restored = taskflow.restore_task(history)
    code = taskflow.is_code_request(restored["query"])
    timeout = (240 if code else 180) if is_glm(model) else (115 if allow_web else 85)
    return Turn(restored["query"], restored["recheck_requested"], code, timeout)


def resolve_config(config, model):
    """Use the native GLM transport; let an explicit model override win.

    The relay's Responses adapter did not emit text for the same GLM request
    that completed over Chat Completions. Do not change the shared config or
    move another model to that transport.
    """
    options = getattr(config, "model_options", {}).get(model, {})
    resolved = copy(config)
    resolved.api_format = options.get("api_format", "chat_completions" if is_glm(model) else config.api_format)
    resolved.thinking = options.get("thinking", "enabled" if is_glm(model) else None)
    return resolved


def build_request(config, model, messages, instructions, specs, *, use_json=False, code=False,
                  reviewing=False, reasoning_effort=None):
    # A planning request can return tool calls or text. Buffer its text until
    # its outcome is known. Final answers use the same streaming transport.
    stream = not reviewing
    tokens = 1200 if specs or reviewing else (4096 if code else 2048)
    effort = reasoning_effort
    if is_glm(model):
        # GLM 5.3/5.4 support low/high/max, and require thinking enabled.
        # A successful relay response to 'none' does not prove it was honored.
        effort = effort or "low"
    if config.api_format == "responses":
        payload = {"model": model, "instructions": instructions, "input": messages,
                   "max_output_tokens": tokens, "store": False, "stream": stream}
        if effort:
            payload["reasoning"] = {"effort": effort}
        if specs and not use_json:
            payload["tools"] = [{"type": "function", **item} for item in specs]
        return "/responses", payload
    payload = {"model": model, "messages": [{"role": "system", "content": instructions}, *messages],
               "max_tokens": tokens, "stream": stream}
    if effort:
        payload["reasoning_effort"] = effort
    thinking = getattr(config, "thinking", None)
    if thinking or model.lower().startswith("deepseek-"):
        payload["thinking"] = {"type": thinking or "disabled"}
        if is_glm(model) and thinking == "enabled":
            payload["thinking"]["clear_thinking"] = False
    if specs and not use_json:
        payload["tools"] = [{"type": "function", "function": item} for item in specs]
        if is_glm(model):
            payload["tool_stream"] = True
    return "/chat/completions", payload
