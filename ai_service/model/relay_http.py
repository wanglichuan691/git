"""Cancelable HTTP reads bounded by the caller's whole request budget."""

from io import BytesIO
import json
import logging
import time
from urllib.error import HTTPError, URLError

import anyio
import httpx

from . import model_transport, relay_stream

_LOG = logging.getLogger(__name__)


async def request(config, base_url, path, payload=None, *, max_bytes, timeout,
                  on_delta=None, on_reasoning=None, check=None, on_data=None):
    headers = {"Authorization": f"Bearer {config.api_key}", "Accept": "application/json",
               "Accept-Encoding": "identity", "User-Agent": "TinyDrive/1.0"}
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload, ensure_ascii=False).encode()
    started = time.monotonic()
    received = 0
    last_data = None
    headers_received = False

    def check_request():
        if check:
            check()

    def note_data(chunk):
        nonlocal received, last_data
        check_request()
        received += len(chunk)
        last_data = time.monotonic()
        if chunk and on_data:
            on_data(len(chunk))

    check_request()
    try:
        # Reasoning models can legitimately buffer output for more than 35 s.
        # The enclosing cancel scope owns the absolute deadline; awaiting a
        # socket read remains cancelable even when no bytes arrive at all.
        with anyio.move_on_after(timeout) as deadline_scope:
            network_timeout = httpx.Timeout(None, connect=min(15, timeout), write=min(15, timeout), pool=min(15, timeout))
            async with httpx.AsyncClient(timeout=network_timeout, follow_redirects=False) as client:
                async with client.stream("POST" if body is not None else "GET", base_url + path,
                                         headers=headers, content=body) as response:
                    headers_received = True
                    check_request()
                    if response.status_code != 200:
                        error_body = bytearray()
                        async for chunk in response.aiter_bytes():
                            check_request()
                            error_body.extend(chunk[:max(0, 8192-len(error_body))])
                            if len(error_body) >= 8192:
                                break
                        raise HTTPError(base_url + path, response.status_code, response.reason_phrase,
                                        dict(response.headers), BytesIO(bytes(error_body)))
                    if response.headers.get("content-type", "").split(";", 1)[0].strip().lower() == "text/event-stream":
                        decoder = relay_stream.Decoder("responses" if path == "/responses" else "chat_completions",
                                                      max_bytes=max_bytes, on_delta=on_delta,
                                                      on_reasoning=on_reasoning, check=check_request)
                        async for chunk in response.aiter_bytes():
                            note_data(chunk)
                            decoder.feed(chunk)
                            if decoder.finished:
                                break
                        return decoder.result()
                    content = bytearray()
                    async for chunk in response.aiter_bytes():
                        note_data(chunk)
                        content.extend(chunk)
                        if len(content) > max_bytes:
                            raise ValueError("中转站响应过长。")
                    check_request()
                    return json.loads(content)
        if deadline_scope.cancel_called:
            raise model_transport.RequestDeadline("本次回复达到处理时限。")
    except httpx.TimeoutException as exc:
        if not headers_received:
            raise model_transport.ConnectionSetupTimeout("模型连接建立超时，本轮尚未收到回复。") from exc
        raise model_transport.ConnectionIdle("模型连接等待数据超时。") from exc
    except (httpx.NetworkError, httpx.RemoteProtocolError) as exc:
        if headers_received:
            raise relay_stream.IncompleteStream("模型连接中断，未收到完整答复。") from exc
        raise URLError("模型连接未能建立。") from exc
    finally:
        _LOG.info("Relay HTTP: path=%s elapsed=%.2f bytes=%d idle=%s headers=%s",
                  path, time.monotonic()-started, received,
                  round(time.monotonic()-last_data, 2) if last_data is not None else None, headers_received)
