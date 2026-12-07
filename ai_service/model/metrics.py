"""Content-free in-process counters for companion chat operations."""

from collections import defaultdict
from threading import Lock

_LOCK = Lock()
_AGENT = {"requests": 0, "succeeded": 0, "tool_calls": 0, "latency_ms": 0.0}
_TOOLS = defaultdict(lambda: {"calls": 0, "succeeded": 0, "latency_ms": 0.0})
_MEMORY = defaultdict(lambda: {"operations": 0, "succeeded": 0})
_JOBS = defaultdict(lambda: {"jobs": 0, "succeeded": 0, "latency_ms": 0.0})
_QUALITY = defaultdict(int)
_MODES = defaultdict(int)
_FAILURES = defaultdict(int)
_MEMORY_TOOLS = {
    "remember_user": "save",
    "list_memories": "list",
    "update_memory": "update",
    "forget_memory": "delete",
}


def record_agent(success, latency_ms, tool_calls):
    with _LOCK:
        _AGENT["requests"] += 1
        _AGENT["succeeded"] += int(success)
        _AGENT["tool_calls"] += tool_calls
        _AGENT["latency_ms"] += latency_ms


def record_tool(name, success, latency_ms):
    with _LOCK:
        item = _TOOLS[name]
        item["calls"] += 1
        item["succeeded"] += int(success)
        item["latency_ms"] += latency_ms
        if name in _MEMORY_TOOLS:
            operation = _MEMORY[_MEMORY_TOOLS[name]]
            operation["operations"] += 1
            operation["succeeded"] += int(success)


def record_job(kind, success, latency_ms):
    with _LOCK:
        item = _JOBS[kind]
        item["jobs"] += 1
        item["succeeded"] += int(success)
        item["latency_ms"] += latency_ms


def record_quality(plan, first, final, repair_attempted):
    with _LOCK:
        _MODES[plan["mode"]] += 1
        obligations = len(plan["obligations"])
        _QUALITY["obligations"] += obligations
        missing = {issue["obligation_id"] for issue in final["issues"] if issue["type"] == "missing"}
        _QUALITY["covered"] += max(0, obligations - len(missing))
        for issue in first["issues"]:
            _QUALITY[issue["type"]] += 1
        _QUALITY["repairs"] += int(repair_attempted)
        _QUALITY["repair_succeeded"] += int(repair_attempted and final["pass"])
        _QUALITY["degraded"] += int(not final["pass"])


def record_failure(flow, reason, remaining_ms, deployment_version):
    key = (flow.get("stage", "unknown"), reason, flow.get("reply_origin", "generated"),
           flow.get("review_status", "pending"), bool(flow.get("repair_attempted")), deployment_version)
    with _LOCK:
        _FAILURES[key] += 1
        _QUALITY["remaining_ms"] = max(0, remaining_ms)


def _rates(item, count_key, total_key):
    count = item[count_key]
    return {
        **item,
        "success_rate": item["succeeded"] / count if count else 0.0,
        "average_latency_ms": item["latency_ms"] / count if count and total_key in item else None,
    }


def snapshot():
    with _LOCK:
        agent = dict(_AGENT)
        requests = agent["requests"]
        agent.update(
            success_rate=agent["succeeded"] / requests if requests else 0.0,
            tool_call_rate=agent["tool_calls"] / requests if requests else 0.0,
            average_latency_ms=agent["latency_ms"] / requests if requests else 0.0,
        )
        obligations = _QUALITY["obligations"]
        repairs = _QUALITY["repairs"]
        quality = {
            **dict(_QUALITY),
            "coverage_rate": _QUALITY["covered"] / obligations if obligations else 0.0,
            "unsupported_rate": _QUALITY["unsupported"] / obligations if obligations else 0.0,
            "irrelevant_rate": _QUALITY["irrelevant"] / obligations if obligations else 0.0,
            "stale_rate": _QUALITY["stale"] / obligations if obligations else 0.0,
            "repair_success_rate": _QUALITY["repair_succeeded"] / repairs if repairs else 0.0,
        }
        failures = [{"stage": key[0], "failure_reason": key[1], "reply_origin": key[2],
                     "review_status": key[3], "repair_attempted": key[4], "deployment_version": key[5],
                     "count": count, "remaining_ms": _QUALITY["remaining_ms"]}
                    for key, count in _FAILURES.items()]
        return {
            "agent": agent,
            "tools": {name: _rates(dict(item), "calls", "latency_ms") for name, item in _TOOLS.items()},
            "memory": {name: _rates(dict(item), "operations", "") for name, item in _MEMORY.items()},
            "jobs": {name: _rates(dict(item), "jobs", "latency_ms") for name, item in _JOBS.items()},
            "quality": quality,
            "modes": dict(_MODES),
            "failures": failures,
        }


def reset():
    with _LOCK:
        _AGENT.update(requests=0, succeeded=0, tool_calls=0, latency_ms=0.0)
        _TOOLS.clear()
        _MEMORY.clear()
        _JOBS.clear()
        _QUALITY.clear()
        _MODES.clear()
        _FAILURES.clear()
