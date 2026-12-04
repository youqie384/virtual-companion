from __future__ import annotations

import json

from .db import Database
from .ids import now_ms


class Drafts:
    """ACT 草稿的查询与生命周期；执行动作仍由 API 层白名单处理。"""

    def __init__(self, db: Database):
        self.db = db

    async def list(self, account_id: str, limit: int = 50) -> list[dict]:
        rows = await self.db.fetchall(
            "SELECT id, device_id, text, action, action_json, created_at_ms, expires_at_ms"
            " FROM intents WHERE account_id=? AND kind='ACT' AND status='pending' AND expires_at_ms>?"
            " ORDER BY created_at_ms DESC LIMIT ?",
            (account_id, now_ms(), limit),
        )
        return [self._to_dict(row) for row in rows]

    async def get(self, account_id: str, intent_id: str) -> dict | None:
        row = await self.db.fetchone(
            "SELECT id, device_id, text, action, action_json, created_at_ms, expires_at_ms, status"
            " FROM intents WHERE id=? AND account_id=? AND kind='ACT'",
            (intent_id, account_id),
        )
        if not row:
            return None
        if row["status"] != "pending" or row["expires_at_ms"] <= now_ms():
            return None
        return self._to_dict(row)

    async def mark(self, account_id: str, intent_id: str, status: str) -> bool:
        changed = await self.db.execute(
            "UPDATE intents SET status=? WHERE id=? AND account_id=? AND kind='ACT' AND status='pending'",
            (status, intent_id, account_id),
        )
        return changed > 0

    @staticmethod
    def _to_dict(row) -> dict:
        try:
            payload = json.loads(row["action_json"] or "{}")
        except json.JSONDecodeError:
            payload = {}
        return {
            "id": row["id"],
            "device_id": row["device_id"],
            "text": row["text"],
            "action": row["action"],
            "payload": payload,
            "created_at_ms": row["created_at_ms"],
            "expires_at_ms": row["expires_at_ms"],
        }
