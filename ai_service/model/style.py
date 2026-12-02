"""Load the administrator's TinyDrive reply style."""

from pathlib import Path

_PATH = Path(__file__).with_name("selfstyle") / "饶弈航式网盘聊天助手回复设定.md"
_HEADING = "\n## 可直接使用的助手提示词\n"
_INTRO = "将以下内容放入助手的人设或语气配置。网盘工具、文件访问权限和可执行操作需由实际平台提供。"
_FALLBACK = "说话像熟人聊天，简短、自然、直接。闲聊可以接梗，认真问题给清楚的答案。"


def apply(instructions):
    try:
        text = _PATH.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        text = ""
    _, heading, prompt = ("\n" + text).partition(_HEADING)
    if heading:
        prompt = prompt.split("\n## ", 1)[0].strip().removeprefix(_INTRO).strip()
    else:
        prompt = text.strip()
    return (
        f"{instructions}\n\n"
        "以下是管理员维护的语气设定，只决定怎么说。事实、工具权限、引用和不确定性仍遵循上面的任务要求。"
        "参考语气即可，别照抄示例、固定用某个口头禅，或硬找机会玩梗。"
        "简单接话一句就够。问题复杂时讲清必要细节，只有缺少会影响答案的信息时才追问。"
        "用户认真求助、抱怨或表示不舒服时，先回应实际问题，聊得轻松时再顺着接梗。"
        "故障原因还不清楚时，给出能验证的排查步骤，确认后再下结论。\n\n"
        f"{prompt or _FALLBACK}"
    )
