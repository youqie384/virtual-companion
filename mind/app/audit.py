from __future__ import annotations

import hashlib
import json

from .db import Database
from .ids import now_ms, ulid


def _digest(prev_hash: str, account_id: str, actor: str, action: str, target_kind: str,
            target_id: str | None, ts: int) -> str:
    body = json.dumps(
        [prev_hash, account_id, actor, action, target_kind, target_id, ts],
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


async def log(db: Database, account_id: str, actor: str, action: str, target_kind: str,
              target_id: str | None = None) -> None:
    """审计只记动作与类别，不记内容；每行携带前行哈希形成链，事务内保证串行不分叉。"""
    async with db.transaction():
        ts = now_ms()
        prev = await db.fetchone(
            "SELECT hash FROM audit_log WHERE account_id=? ORDER BY ts_ms DESC, rowid DESC LIMIT 1",
            (account_id,),
        )
        prev_hash = prev["hash"] if prev else ""
        row_hash = _digest(prev_hash, account_id, actor, action, target_kind, target_id, ts)
        await db.execute(
            "INSERT INTO audit_log(id, account_id, actor, action, target_kind, target_id, prev_hash, hash, ts_ms)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (ulid(ts), account_id, actor, action, target_kind, target_id, prev_hash, row_hash, ts),
        )
