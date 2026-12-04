from __future__ import annotations

import os
import random
import time

_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def _encode(value: int, length: int) -> str:
    chars = []
    for _ in range(length):
        chars.append(_ALPHABET[value & 31])
        value >>= 5
    return "".join(reversed(chars))


def ulid(ts_ms: int | None = None) -> str:
    """Crockford Base32 ULID：48 位时间 + 80 位随机，单调性足够做去重键。"""
    ts = int(time.time() * 1000) if ts_ms is None else int(ts_ms)
    randomness = int.from_bytes(os.urandom(10), "big")
    return _encode(ts, 10) + _encode(randomness, 16)


def now_ms() -> int:
    return int(time.time() * 1000)
