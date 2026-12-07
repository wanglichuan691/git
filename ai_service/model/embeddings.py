"""OpenAI-compatible embeddings for document retrieval."""

import math
from concurrent.futures import ThreadPoolExecutor
from functools import partial

_BATCH_SIZE = 32
_MAX_BATCH_WORKERS = 4
_MAX_RESPONSE_BYTES = 16 * 1024 * 1024
_TIMEOUT_SECONDS = 30


class EmbeddingError(Exception):
    pass


def _embed_batch(config, batch, relay):
    response = relay(config, "/embeddings", {
        "model": config.embedding_model,
        "input": batch,
        "encoding_format": "float",
    }, max_bytes=_MAX_RESPONSE_BYTES, timeout=_TIMEOUT_SECONDS)
    rows = response["data"]
    if not isinstance(rows, list) or len(rows) != len(batch):
        raise ValueError("embedding count mismatch")
    rows = sorted(rows, key=lambda row: row["index"])
    vectors = []
    for offset, row in enumerate(rows):
        if row["index"] != offset:
            raise ValueError("embedding index mismatch")
        vector = row["embedding"]
        if (not isinstance(vector, list) or not vector
                or any(type(value) not in (int, float) or not math.isfinite(value) for value in vector)):
            raise ValueError("invalid embedding")
        vectors.append(vector)
    return vectors


def embed(config, texts, relay):
    batches = [texts[start:start + _BATCH_SIZE] for start in range(0, len(texts), _BATCH_SIZE)]
    try:
        if len(batches) <= 1:
            grouped = [_embed_batch(config, batch, relay) for batch in batches]
        else:
            with ThreadPoolExecutor(max_workers=min(_MAX_BATCH_WORKERS, len(batches)),
                                    thread_name_prefix="relay-embeddings") as pool:
                grouped = list(pool.map(partial(_embed_batch, config, relay=relay), batches))
    except TimeoutError as exc:
        raise EmbeddingError("Embedding 向量接口响应超时，请检查中转站或稍后重试。") from exc
    except (ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
        raise EmbeddingError("中转站未返回有效向量，请检查 embedding_model 和 /embeddings 接口。") from exc
    vectors = [vector for group in grouped for vector in group]
    if vectors and any(len(vector) != len(vectors[0]) for vector in vectors):
        raise EmbeddingError("中转站返回的向量维度不一致，请检查 Embedding 模型配置。")
    return vectors
