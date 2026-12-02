"""Select evidence from the user's document before asking the relay model."""

import re
import unicodedata

_BLOCK_CHARS = 600
_MAX_PASSAGES = 3
_WORDS = re.compile(r"[a-z]+|\d+(?:\.\d+)?|[\u3400-\u9fff]+")
_NUMBER = re.compile(r"(?<![\d.])\d+(?:\.\d+)?(?![\d.])")
_RANGE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:cm|kg|厘米|斤|公斤)?\s*[-‐‑–—~至到]\s*(\d+(?:\.\d+)?)")
_COMMON = {"请问", "告诉", "怎么", "如何", "什么", "这个", "那个", "一下", "能不", "不能", "那我", "根据"}


class FileQuestionError(Exception):
    pass


def _normalize(value):
    return unicodedata.normalize("NFKC", value).casefold()


def _terms(normalized):
    words = set()
    for word in _WORDS.findall(normalized):
        if "\u3400" <= word[0] <= "\u9fff":
            words.update(word[i:i + 2] for i in range(len(word) - 1))
        elif word[0].isalpha():
            words.add(word)
    return words - _COMMON


def _blocks(text):
    lines = []
    length = 0
    for line_no, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        for offset in range(0, len(line), _BLOCK_CHARS):
            part = line[offset:offset + _BLOCK_CHARS]
            if lines and length + len(part) + 1 > _BLOCK_CHARS:
                yield lines[0][0], lines[-1][0], "\n".join(content for _, content in lines)
                lines, length = [], 0
            lines.append((line_no, part))
            length += len(part) + 1
    if lines:
        yield lines[0][0], lines[-1][0], "\n".join(content for _, content in lines)


def retrieve(text, question, previous_questions=()):
    """Rank document blocks using lexical matches and numeric ranges."""
    if not any(char.isalnum() for char in text):
        raise FileQuestionError("该文件没有可提取的文字。扫描版 PDF 请先转成带文字的 PDF。")
    query = _normalize(question)
    earlier = _normalize(" ".join(previous_questions))
    latest = _terms(query)
    prior = _terms(earlier)
    numbers = {float(n) for n in _NUMBER.findall(query)}
    prior_numbers = {float(n) for n in _NUMBER.findall(earlier)} - numbers

    def score(block):
        normalized = _normalize(block[2])
        terms = _terms(normalized)
        exact = {float(n) for n in _NUMBER.findall(normalized)}
        ranges = [(float(low), float(high)) for low, high in _RANGE.findall(normalized)]
        def count_matches(values, exact_points, range_points):
            return sum(exact_points if n in exact
                       else range_points if any(low <= n <= high for low, high in ranges)
                       else 0 for n in values)

        return (4 * len(latest & terms) + len(prior & terms)
                + count_matches(numbers, 6, 4) + count_matches(prior_numbers, 2, 1))

    blocks = list(_blocks(text))
    ranked = sorted(((score(block), index) for index, block in enumerate(blocks)),
                    key=lambda item: -item[0])
    hits = [index for relevance, index in ranked if relevance > 0][:_MAX_PASSAGES]
    selected = hits or list(range(min(len(blocks), _MAX_PASSAGES)))
    return [
        {"id": number, "line_start": start, "line_end": end, "text": content}
        for number, (start, end, content) in enumerate((blocks[index] for index in sorted(selected)), 1)
    ]
