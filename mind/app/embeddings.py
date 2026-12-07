from __future__ import annotations

import hashlib
import logging
import math
import re
from array import array

import httpx

from .audit import log as audit_log
from .llm import async_client, post_json_with_retry

log = logging.getLogger("mind.embeddings")

LOCAL_DIM = 128
TOKEN_RE = re.compile(r"[a-z0-9]+|[\u4e00-\u9fff]")


def local_embed(text: str, dim: int = LOCAL_DIM) -> list[float]:
    """无模型时的确定性词袋向量：字符/词哈希 + 中文 bigram，足够做本地相关性排序。"""
    tokens = TOKEN_RE.findall((text or "").lower())
    cjk = [ch for ch in (text or "") if "\u4e00" <= ch <= "\u9fff"]
    tokens.extend(f"{cjk[i]}{cjk[i + 1]}" for i in range(len(cjk) - 1))
    vector = [0.0] * dim
    for token in tokens:
        digest = hashlib.md5(token.encode("utf-8")).digest()
        index = int.from_bytes(digest[:4], "little") % dim
        vector[index] += 1.0 if digest[4] % 2 == 0 else -1.0
    norm = math.sqrt(sum(value * value for value in vector)) or 1.0
    return [value / norm for value in vector]


def pack(vector: list[float]) -> bytes:
    return array("f", vector).tobytes()


def unpack(blob: bytes) -> list[float]:
    values = array("f")
    values.frombytes(blob)
    return list(values)


def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


async def embed_text(settings, text: str, *, db=None, account_id: str | None = None) -> list[float]:
    """优先用 OpenAI 兼容 /embeddings；未配置向量模型、失败或维度异常时退回本地向量。"""
    base = getattr(settings, "llm_base_url", None)
    embed_model = getattr(settings, "llm_embed_model", "")
    if base and embed_model:
        try:
            if db is not None and account_id:
                await audit_log(db, account_id, "system", "llm.egress", "embedding")
            headers = {}
            if getattr(settings, "llm_api_key", None):
                headers["Authorization"] = f"Bearer {settings.llm_api_key}"
            async with async_client(10) as client:
                response = await post_json_with_retry(
                    client,
                    f"{base.rstrip('/')}/embeddings",
                    headers=headers,
                    json_body={"model": embed_model, "input": text[:4000]},
                )
                vector = response.json()["data"][0]["embedding"]
                if isinstance(vector, list) and vector:
                    return [float(value) for value in vector]
        except Exception as exc:
            log.warning("remote embedding failed, using local: %s", exc)
    return local_embed(text)
