"""Select evidence from the user's document before asking the relay model."""

import re
import unicodedata
from array import array
from collections import OrderedDict
from hashlib import sha256
from math import isfinite, sqrt
from threading import Lock

_BLOCK_CHARS = 600
_MAX_PASSAGES = 3
_VECTOR_CACHE_SIZE = 8
_VECTOR_CACHE = OrderedDict()
_VECTOR_CACHE_LOCK = Lock()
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


def _vectors(values, expected):
    if not isinstance(values, (list, tuple)) or len(values) != expected:
        raise FileQuestionError("中转站返回的向量数量不正确，请检查 Embedding 接口。")
    result = []
    try:
        for value in values:
            if (not isinstance(value, (list, tuple, array)) or not value
                    or any(type(number) not in (int, float) or not isfinite(number) for number in value)):
                raise ValueError("invalid vector")
            result.append(array("f", value))
    except (ValueError, TypeError, OverflowError) as exc:
        raise FileQuestionError("中转站返回了无效向量，请检查 Embedding 模型配置。") from exc
    if result and any(len(vector) != len(result[0]) for vector in result):
        raise FileQuestionError("中转站返回的向量维度不一致，请检查 Embedding 模型配置。")
    return result


def _semantic_vectors(blocks, query, embed, cache_key):
    document_vectors = None
    if cache_key is not None:
        with _VECTOR_CACHE_LOCK:
            document_vectors = _VECTOR_CACHE.get(cache_key)
            if document_vectors is not None:
                _VECTOR_CACHE.move_to_end(cache_key)
    if document_vectors is None:
        values = _vectors(embed([query, *(block[2] for block in blocks)]), len(blocks) + 1)
        query_vector, document_vectors = values[0], tuple(values[1:])
        if cache_key is not None:
            with _VECTOR_CACHE_LOCK:
                _VECTOR_CACHE[cache_key] = document_vectors
                _VECTOR_CACHE.move_to_end(cache_key)
                while len(_VECTOR_CACHE) > _VECTOR_CACHE_SIZE:
                    _VECTOR_CACHE.popitem(last=False)
    else:
        query_vector = _vectors(embed([query]), 1)[0]
    return query_vector, document_vectors


def _cosine(left, right, left_norm, right_norm):
    if not left_norm or not right_norm:
        return 0.0
    return max(0.0, sum(a * b for a, b in zip(left, right)) / (left_norm * right_norm))


def retrieve(text, question, previous_questions=(), *, embed=None, cache_key=None):
    """Rank blocks semantically when embeddings are configured, otherwise lexically."""
    if not any(char.isalnum() for char in text):
        raise FileQuestionError("该文件没有可提取的文字。扫描版 PDF 请先转成带文字的 PDF。")
    previous_questions = tuple(previous_questions)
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
    lexical_scores = [score(block) for block in blocks]
    if embed is None:
        ranked = sorted(((relevance, index) for index, relevance in enumerate(lexical_scores)),
                        key=lambda item: -item[0])
        hits = [index for relevance, index in ranked if relevance > 0][:_MAX_PASSAGES]
        selected = hits or list(range(min(len(blocks), _MAX_PASSAGES)))
    else:
        semantic_query = "\n".join((*previous_questions, question))
        if cache_key is not None:
            cache_key = (cache_key, sha256(text.encode()).digest())
        query_vector, document_vectors = _semantic_vectors(blocks, semantic_query, embed, cache_key)
        query_norm = sqrt(sum(value * value for value in query_vector))
        norms = [sqrt(sum(value * value for value in vector)) for vector in document_vectors]
        largest_lexical = max(lexical_scores, default=0)
        combined = [
            _cosine(query_vector, vector, query_norm, norms[index])
            + (lexical_scores[index] / largest_lexical if largest_lexical else 0.0)
            for index, vector in enumerate(document_vectors)
        ]
        selected = sorted(range(len(blocks)), key=lambda index: -combined[index])[:_MAX_PASSAGES]
    return [
        {"id": number, "line_start": start, "line_end": end, "text": content}
        for number, (start, end, content) in enumerate((blocks[index] for index in sorted(selected)), 1)
    ]
