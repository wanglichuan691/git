"""One cancelable request, with no implicit retries or generation restarts."""

from functools import partial
import inspect
import logging
from threading import Event
import time

import anyio

_LOG = logging.getLogger(__name__)


class RequestCanceled(Exception):
    pass


class RequestDeadline(TimeoutError):
    """The caller's absolute stage/turn budget expired."""


class ConnectionIdle(TimeoutError):
    """No network data arrived within the socket read timeout."""


class ConnectionSetupTimeout(TimeoutError):
    """Connection/TLS/response headers did not arrive in time."""


async def request(config, path, payload, relay, timeout, *, canceled=None, on_delta=None, on_reasoning=None):
    finished = Event()
    started = time.monotonic()
    deadline = started + timeout
    chars = 0
    first_text = None
    first_reasoning = None
    outcome = "failed"

    def check():
        if finished.is_set() or (canceled is not None and canceled.is_set()):
            raise RequestCanceled("本次回复已停止。")
        if time.monotonic() >= deadline:
            raise RequestDeadline("本次回复达到处理时限。")

    def delta(text):
        nonlocal chars, first_text
        check()
        chars += len(text)
        if first_text is None:
            first_text = round(time.monotonic() - started, 2)
        if on_delta:
            on_delta(text)

    def reasoning():
        nonlocal first_reasoning
        check()
        if first_reasoning is None:
            first_reasoning = round(time.monotonic() - started, 2)
        if on_reasoning:
            on_reasoning()

    async def watch(scope):
        while not canceled.is_set():
            await anyio.sleep(.1)
        scope.cancel()

    # The worker sees the same guard before every event and cannot publish
    # after the waiting coroutine exits, including after a deadline.
    options = {"on_delta": delta, "on_reasoning": reasoning, "request_check": check} if payload.get("stream") else {}
    call = partial(relay, config, path, payload, timeout=timeout, **options)

    async def invoke():
        if inspect.iscoroutinefunction(relay):
            return await call()
        return await anyio.to_thread.run_sync(call, abandon_on_cancel=True)
    try:
        check()
        with anyio.move_on_after(timeout) as deadline_scope:
            if canceled is None:
                result = await invoke()
            else:
                with anyio.CancelScope() as cancel_scope:
                    async with anyio.create_task_group() as group:
                        group.start_soon(watch, cancel_scope)
                        try:
                            result = await invoke()
                        finally:
                            group.cancel_scope.cancel()
                if cancel_scope.cancel_called:
                    raise RequestCanceled("本次回复已停止。")
        if deadline_scope.cancel_called:
            raise RequestDeadline("本次回复达到处理时限。")
        check()
        outcome = "completed"
        return result
    except BaseException as exc:
        root = exc
        while getattr(root, "exceptions", ()):
            root = root.exceptions[0]
        outcome = type(root).__name__
        raise
    finally:
        finished.set()
        _LOG.info("Model request: model=%s path=%s stream=%s budget=%.1f elapsed=%.2f first_reasoning=%s first_text=%s chars=%d outcome=%s",
                  payload.get("model"), path, bool(payload.get("stream")), timeout,
                  time.monotonic()-started, first_reasoning, first_text, chars, outcome)
