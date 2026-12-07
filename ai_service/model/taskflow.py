"""Shared task planning, evidence normalization, and answer acceptance contracts."""

import json
import re
from datetime import datetime, timezone

from . import memories

_EMPATHY = re.compile(r"累|难受|烦|焦虑|伤心|崩溃|压力|不开心|委屈|抑郁|痛苦|孤独")
_FACT = re.compile(r"新闻|最新|近期|天气|时间|几点|什么|哪里|谁|查|搜|开放|价格|发布|事实|真假|是不是|有没有")
_RECOMMEND = re.compile(r"推荐|建议|去哪|去哪玩|看什么|读什么|玩什么|周末安排|怎么选|适合")
_OPINION = re.compile(r"怎么看|觉得|评价|好不好|值不值|你认为|你喜欢吗")
_EXTERNAL = re.compile(r"提醒|日历|发送|创建|下单|订票|预约|付款")
_BOOK = re.compile(r"书|小说|作者|阅读|文学作品")
_WEATHER = re.compile(r"天气|下雨|气温|出门|户外|散步|爬山|露营|动物园|逛公园|下午|周末|今天|明天")
_CLAUSES = re.compile(r"[，。！？；\n]+")
_REPAIR = {"targeted_search", "new_search", "rewrite", "clarify", "degrade"}
_ISSUES = {"missing", "unsupported", "irrelevant", "stale", "conflict", "permission", "style", "format", "other"}
TIME_QUESTION = re.compile(
    r"(?:请问|请告诉我|告诉我)?\s*(?:"
    r"(?:现在|当前)(?:的)?(?:时间|日期(?:和时间)?)"
    r"|(?:现在|北京时间(?:现在)?)(?:是)?(?:几点(?:钟)?|什么时间)"
    r"|北京时间|今天的日期|今天(?:是)?(?:几号|星期几|周几|什么日期)"
    r")\s*[？?。！!]*"
)
PLAN_TOOL = "update_plan"
PUBLIC_TOOLS = frozenset(("search_web", "read_webpage", "get_weather", "search_books"))
_STEP_STATUS = {"pending", "active", "done", "blocked"}
_TASK_LABELS = {"empathy":"回应你的感受", "fact":"核实事实和来源", "recommendation":"结合条件给出建议",
                "opinion":"说明评价依据", "file":"阅读文件并核对原文", "memory":"处理你授权的记忆操作",
                "external_action":"确认可执行的操作", "companion":"理解上下文并回应"}


def planning_tool():
    return {
        "name":PLAN_TOOL,
        "description":(
            "为复杂问题制定或调整可展示给用户的简短计划。记录目标、待核实项、信息缺口和下一步行动，"
            "不要输出逐字内部思维链。简单闲聊直接回答，无需调用。取证遇到失败、只有简介或来源矛盾时可更新计划。"
            "needed_tools 可申请本轮需要的公开信息工具，但只有用户开启联网时才会开放；不能申请记忆或写入权限。"
        ),
        "parameters":{
            "type":"object", "properties":{
                "goal":{"type":"string", "maxLength":160, "description":"本轮要完成的目标"},
                "summary":{"type":"string", "maxLength":240, "description":"简短说明已有依据、信息缺口和下一步动作"},
                "steps":{"type":"array", "minItems":1, "maxItems":5, "items":{
                    "type":"object", "properties":{
                        "title":{"type":"string", "maxLength":100},
                        "status":{"type":"string", "enum":["pending", "active", "done", "blocked"]},
                    }, "required":["title", "status"], "additionalProperties":False,
                }},
                "needed_tools":{"type":"array", "maxItems":4,
                                "items":{"type":"string", "enum":sorted(PUBLIC_TOOLS)}},
            }, "required":["goal", "steps"], "additionalProperties":False,
        },
    }


def parse_outline(arguments):
    if not isinstance(arguments, dict):
        raise ValueError("计划格式无效。")
    def text(value, limit, required=False):
        if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
            raise ValueError("计划内容为空或过长。")
        return value.strip()
    goal = text(arguments.get("goal"),160,True)
    summary = text(arguments.get("summary", ""),240)
    steps = arguments.get("steps")
    if not isinstance(steps,list) or not 1 <= len(steps) <= 5:
        raise ValueError("计划应包含 1 至 5 个步骤。")
    normalized = []
    for step in steps:
        if (not isinstance(step,dict) or not isinstance(step.get("status"),str)
                or step["status"] not in _STEP_STATUS):
            raise ValueError("计划步骤状态无效。")
        normalized.append({"title":text(step.get("title"),100,True), "status":step["status"]})
    needed = arguments.get("needed_tools", [])
    if (not isinstance(needed,list) or len(needed)>4
            or any(not isinstance(name,str) or name not in PUBLIC_TOOLS for name in needed)):
        raise ValueError("计划只能申请公开信息工具。")
    return {"goal":goal, "summary":summary, "steps":normalized, "needed_tools":list(dict.fromkeys(needed))}


def is_code_request(question):
    return bool(re.search(r"写.*(?:代码|程序)|(?:代码|程序).*实现|用\s*(?:python|javascript|java|c\+\+).*实现", question, re.I))


def initial_outline(plan, question=""):
    if is_code_request(question):
        return {"summary":"明确实现方式，编写代码并说明运行方法。", "steps":[
            {"title":"明确实现方式与依赖", "status":"pending"},
            {"title":"编写完整代码", "status":"pending"},
            {"title":"说明运行方法与注意事项", "status":"pending"},
        ]}
    steps = [{"title":_TASK_LABELS[item["type"]], "status":"pending"} for item in plan["obligations"]]
    return {"summary":"、".join(step["title"] for step in steps), "steps":steps[:5]}


def citation_ids(text):
    # Numeric list indexes inside examples are code, not source references.
    prose = re.sub(r"```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\n]*`", "", text)
    return {int(number) for number in re.findall(r"\[(\d{1,2})\]", prose)}


def observe_result(name, result):
    if result.get("error"):
        return {"status":"blocked", "summary":"本次未取得可用资料。" + str(result["error"])[:160],
                "next_step":"更换查询词或来源，不重复同一失败请求；仍缺少证据时明确说明。"}
    if name == "read_webpage" and result.get("content_kind") == "metadata":
        return {"status":"partial", "summary":"只取得网页标题和简介，尚未取得完整正文。",
                "next_step":"判断简介是否足以支持问题；细节不足时改查具体公告、其他页面或定向搜索。"}
    if name == "search_web":
        count = len(result.get("sources", []))
        return {"status":"partial", "summary":f"找到 {count} 条候选来源，目前取得的是搜索摘要。",
                "next_step":"根据问题判断是否还需读取正文或交叉核对；资料足够就直接回答。"}
    return {"status":"available", "summary":"已取得网页正文。" if name == "read_webpage" else "已取得工具结果。",
            "next_step":"核对是否覆盖当前问题；有缺项再补查，足够时组织回答并标注来源与不确定之处。"}


def _obligation(kind):
    return {
        "id": "",
        "type": kind,
        "needs_evidence": "if_current" if kind == "recommendation" else kind in ("fact", "file", "memory", "external_action"),
        "freshness": kind in ("fact", "recommendation"),
    }


def restore_task(history):
    latest = history[-1].get("content", "") if history else ""
    recheck = bool(re.search(r"再查|重新查|重新核|不对|错了|查证|核实一下|再确认", latest))
    continuation = bool(re.fullmatch(r"\s*(?:请)?(?:继续|接着|继续写|继续输出|没写完|输出卡住了|又超时了|还是超时了)[。！!？?\s]*", latest))
    if not recheck and not continuation:
        return {"query": latest, "recheck_requested": False}
    earlier = [item["content"] for item in history[:-1] if item.get("role") == "user"]
    # Repeated short objections refer to the last substantive question, not to
    # another objection. Do not treat earlier assistant claims as evidence.
    def objection_only(text):
        remainder = re.sub(r"我就是让你|我让你|你的结果|你查的|你说的|你答的|你回答的|你|这个|这|好像|还是|又|再|重新|查查|查一下|看看|核实|确认|不对吧|不对|错了|错误|一下|仔细|请|帮我|给我|在|去|查|看|呢|吧|呀|啊|了|[\s，。！？?!]", "", text)
        return not remainder or bool(re.fullmatch(r"继续|接着|继续写|继续输出|没写完|输出卡住了|超时了", remainder))
    candidates = [text for text in earlier if not objection_only(text)]
    # A brief local clock lookup must not replace the topic being checked.
    # Explicit objections about the time still keep the clock question.
    if not re.search(r"时间|日期|几点|几号|星期|周几", latest):
        substantive = [text for text in candidates if not TIME_QUESTION.fullmatch(text)]
        candidates = substantive or candidates
    previous = candidates[-1] if candidates else ""
    query = (previous + "\n" if previous else "") + ("请重新核实：" if recheck else "") + latest
    return {"query": query, "recheck_requested": recheck}


def recheck_history(history, query):
    """Keep user context for pronouns, without recycling disputed claims."""
    context = [item["content"] for item in history[:-1]
               if item.get("role") == "user" and not TIME_QUESTION.fullmatch(item["content"])][-4:]
    prefix = ("此前用户的问题（仅用于理解指代，以本次任务为准）：\n" + json.dumps(context, ensure_ascii=False) + "\n") if context else ""
    return [{"role": "user", "content": prefix + "本次需重新核实的问题：\n" + query}]


def create_plan(question, *, file_attached=False, allow_web=False):
    obligations = []
    needs_empathy = bool(_EMPATHY.search(question))
    if needs_empathy:
        obligations.append(_obligation("empathy"))
    if file_attached:
        obligations.append(_obligation("file"))
    if memories.can_manage(question) or memories.can_save(question):
        obligations.append(_obligation("memory"))
    if _EXTERNAL.search(question) and not memories.can_manage(question):
        obligations.append(_obligation("external_action"))
    for clause in filter(None, (part.strip() for part in _CLAUSES.split(question))):
        if _FACT.search(clause):
            obligations.append(_obligation("fact"))
        if _RECOMMEND.search(clause):
            obligations.append(_obligation("recommendation"))
        if _OPINION.search(clause):
            obligations.append(_obligation("opinion"))
    if not obligations:
        obligations.append(_obligation("companion"))
    unique = []
    kinds = set()
    for item in obligations:
        if item["type"] not in kinds:
            kinds.add(item["type"])
            item["id"] = chr(ord("a") + len(unique))
            unique.append(item)
    allowed = []
    if memories.can_manage(question):
        allowed.extend(("list_memories", "update_memory", "forget_memory"))
    elif memories.can_save(question):
        allowed.append("remember_user")
    if allow_web and not any(item["type"] == "memory" for item in unique) and any(
            item["type"] in ("fact", "recommendation") for item in unique):
        allowed.extend(("search_web", "read_webpage"))
        if _WEATHER.search(question):
            allowed.append("get_weather")
        if _BOOK.search(question):
            allowed.append("search_books")
    mode = unique[0]["type"] if len(unique) == 1 else "mixed"
    return {
        "mode": mode,
        "needs_empathy": needs_empathy,
        "obligations": unique,
        "allowed_tools": list(dict.fromkeys(allowed)),
    }


def filter_tools(plan, specs):
    allowed = set(plan["allowed_tools"])
    return [item for item in specs if item["name"] in allowed]


def evidence_ids(plan):
    return [item["id"] for item in plan["obligations"] if item["needs_evidence"]]


def _now():
    return datetime.now(timezone.utc).isoformat()


def from_tool_result(result, plan, fetched_at=None):
    if isinstance(fetched_at, (int, float)):
        fetched_at = datetime.fromtimestamp(fetched_at, timezone.utc).isoformat()
    evidence = []
    text = result.get("text", "")
    for index, source in enumerate(result.get("sources", []), 1):
        evidence.append({
            "source_id": f"s{source.get('id', index)}",
            "title": source.get("title", ""),
            "url": source.get("url"),
            "excerpt": text[:6000] if text else source.get("snippet", ""),
            "published_at": source.get("published_at"),
            "updated_at": source.get("updated_at"),
            "fetched_at": fetched_at or _now(),
            "relevance_to": evidence_ids(plan),
        })
    return evidence


def from_passages(filename, passages, plan):
    return [{
        "source_id": f"s{item['id']}",
        "title": filename,
        "url": None,
        "excerpt": item["text"],
        "published_at": None,
        "updated_at": None,
        "fetched_at": _now(),
        "relevance_to": evidence_ids(plan),
        "lines": [item["line_start"], item["line_end"]],
    } for item in passages]


def from_memories(items, plan):
    return [{
        "source_id": f"memory-{item['id']}",
        "title": f"个人记忆 · {item['category']}",
        "url": None,
        "excerpt": item["content"],
        "published_at": None,
        "updated_at": item["updated_at"],
        "fetched_at": _now(),
        "relevance_to": evidence_ids(plan),
    } for item in items]


def review_policy():
    return (
        "你是逐项答案验收器，不要回答用户问题。输入包含用户原话、本轮任务计划、草稿和统一证据。"
        "逐个 obligation 检查是否回答完整、证据是否真正支持对应结论、来源是否相关和过时、"
        "事实与建议或推测是否区分，以及是否遵守联网、记忆权限和陪聊风格。"
        "fetched_at 只是抓取时间，不能据此认定内容是最新的；标题或实体名相似不代表内容相关。"
        "情绪倾诉先回应情绪，不强行幽默、积极劝说或连续追问。只标实际问题，不因个人风格偏好判错。"
        "用户要求重新核实时，核对本轮证据与答复；用户质疑本身不是反证，再次查询仍得到相同结果可以通过。"
        '只输出 JSON：{"pass":true,"issues":[],"repair":"rewrite"}。'
        "失败时 issues 每项为 {\"obligation_id\":\"a\",\"type\":\"missing\",\"message\":\"具体问题\"}，"
        "type 只能是 missing、unsupported、irrelevant、stale、conflict、permission、style、format、other。"
        "repair 只能是 targeted_search（只补查缺失项）、new_search（换查询或来源）、"
        "rewrite（资料足够只需补写或改写）、clarify（需要说明冲突或不确定性）、degrade（只能保留可靠部分）。"
    )


def parse_review(text):
    try:
        raw = text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        verdict = json.loads(raw)
        if not isinstance(verdict, dict) or type(verdict.get("pass")) is not bool:
            raise ValueError("invalid verdict")
        issues = verdict.get("issues")
        repair = verdict.get("repair")
        if not isinstance(issues, list) or repair not in _REPAIR:
            raise ValueError("invalid issues")
        normalized = []
        for issue in issues[:6]:
            if (not isinstance(issue, dict) or not isinstance(issue.get("obligation_id"), str)
                    or issue.get("type") not in _ISSUES or not isinstance(issue.get("message"), str)):
                raise ValueError("invalid issue")
            normalized.append({"obligation_id": issue["obligation_id"][:16], "type": issue["type"],
                               "message": issue["message"][:240]})
        if not verdict["pass"] and not normalized:
            raise ValueError("missing issues")
        return {"pass": verdict["pass"], "issues": normalized, "repair": repair}
    except (ValueError, TypeError) as exc:
        raise ValueError("答案验收结果格式无效。") from exc


def issue_summary(verdict):
    return "；".join(f"{item['obligation_id']}:{item['type']}:{item['message']}" for item in verdict["issues"])[:1200]


def correction_instruction(plan, draft, verdict):
    return (
        f"\n本轮任务计划：{json.dumps(plan, ensure_ascii=False)}"
        f"\n上次草稿：{draft[:4000]}\n逐项验收未通过：{issue_summary(verdict)}"
        "\n只修复指出的待办项，保留已经可靠的部分，不向用户提及计划或验收过程。"
    )


