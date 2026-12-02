# 本地分析引擎：不依赖外部大模型，离线可用。
# 摘要 = 提取式（关键词覆盖打分取 top 句）；关键词 = 英文词频 + 中文 bigram；
# 分类 = 固定白名单规则。接口与大模型版一致，未来换真模型只需替换 analyze()。

import re
from collections import Counter

# 固定分类白名单：不让模型随意发明类别，避免失控
CATEGORIES = ["工作", "学习", "财务", "合同", "代码", "图片", "其他"]

_CATEGORY_RULES = {
    "代码": ["include", "import", "def ", "class ", "int main", "return 0",
             "函数", "代码", "编译", "git"],
    "合同": ["合同", "甲方", "乙方", "协议", "违约", "签署",
             "contract", "agreement"],
    "财务": ["发票", "报销", "金额", "账单", "工资", "税",
             "invoice", "budget", "payment", "salary", "expense"],
    "学习": ["笔记", "教程", "学习", "总结", "原理", "epoll", "linux",
             "论文", "课程", "tutorial", "notes", "study", "paper"],
    "工作": ["项目", "需求", "会议", "计划", "排期", "周报", "okr", "kpi",
             "project", "meeting", "schedule", "requirement", "milestone"],
}

_EN_WORD_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9_+.#-]{2,}")
_ZH_RE = re.compile(r"[一-鿿]+")
_SENT_SPLIT_RE = re.compile(r"[。！？!?\n]")

_EN_STOPWORDS = {
    "the", "and", "for", "are", "with", "this", "that", "from", "you",
    "your", "have", "has", "not", "but", "all", "can", "was", "were",
    "will", "would", "http", "https", "com", "www",
}


def _keywords(text: str, topn: int = 5) -> list[str]:
    """英文按词频（去停用词），中文按 bigram 频率，合并取前 topn。"""
    words = [w.lower() for w in _EN_WORD_RE.findall(text)]
    words = [w for w in words if w not in _EN_STOPWORDS and not w.isdigit()]
    zh_bigrams = []
    for seg in _ZH_RE.findall(text):
        # 连续中文段取 bigram 滑窗；"的的/了了" 这类重复字滤掉
        for i in range(len(seg) - 1):
            bg = seg[i:i + 2]
            if bg[0] != bg[1]:
                zh_bigrams.append(bg)
    counter = Counter(words) + Counter(zh_bigrams)
    return [w for w, _ in counter.most_common(topn * 2)][:topn]


def _classify(text: str, filename: str) -> tuple[str, float]:
    """规则分类：命中类别关键词数越多置信度越高。"""
    haystack = (text[:20000] + " " + filename).lower()
    best, best_hits = "其他", 0
    for cat, kws in _CATEGORY_RULES.items():
        hits = sum(1 for k in kws if k in haystack)
        if hits > best_hits:
            best, best_hits = cat, hits
    if best == "其他":
        return best, 0.50
    return best, min(0.60 + 0.08 * best_hits, 0.95)


def _summary(text: str, keywords: list[str], max_sents: int = 3) -> str:
    """提取式摘要：按「关键词覆盖数 + 位置靠前」打分，取 top 句按原文顺序拼接。"""
    sents = [s.strip() for s in _SENT_SPLIT_RE.split(text)]
    sents = [s for s in sents if 10 <= len(s) <= 200]
    if not sents:
        return ""
    scored = []
    for i, s in enumerate(sents[:200]):
        hit = sum(1 for k in keywords if k in s)
        scored.append((hit, -i, s))  # 关键词多的优先，并列取靠前
    top = sorted(scored, reverse=True)[:max_sents]
    ordered = sorted(top, key=lambda t: -t[1])  # 恢复原文顺序
    return "。".join(s for _, _, s in ordered) + "。"


def analyze(text: str, filename: str) -> dict:
    """分析入口：返回与模型版一致的结构化 JSON。"""
    text = text.strip()
    if not text:
        return {
            "summary": "未能提取到文本内容（可能是扫描件或空文件）。",
            "keywords": [],
            "category": "其他",
            "confidence": 0.30,
            "model": "local-v2",
        }
    keywords = _keywords(text)
    category, confidence = _classify(text, filename)
    return {
        "summary": _summary(text, keywords),
        "keywords": keywords,
        "category": category,
        "confidence": round(confidence, 2),
        "model": "local-v2",
    }
