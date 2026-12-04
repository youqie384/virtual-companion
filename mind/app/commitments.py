from __future__ import annotations

from .audit import log
from .db import Database
from .ids import now_ms, ulid


class Commitments:
    """承诺/提醒的单一执行态来源；memories 只存叙述引用。"""

    def __init__(self, db: Database):
        self.db = db

    async def create(self, account_id: str, content: str, due_at_ms: int | None = None,
                     source: str = "dialogue") -> str:
        commitment_id = ulid()
        await self.db.execute(
            "INSERT INTO commitments(id, account_id, due_at_ms, content, status, created_at_ms, source)"
            " VALUES (?,?,?,?, 'open', ?,?)",
            (commitment_id, account_id, due_at_ms, content[:500], now_ms(), source),
        )
        await log(self.db, account_id, "system", "commitment.create", "commitment", commitment_id)
        return commitment_id

    async def list(self, account_id: str, include_done: bool = False, limit: int = 50) -> list[dict]:
        where = "" if include_done else " AND status='open'"
        rows = await self.db.fetchall(
            "SELECT id, content, due_at_ms, status, created_at_ms, notified_at_ms"
            f" FROM commitments WHERE account_id=?{where} ORDER BY"
            " CASE WHEN due_at_ms IS NULL THEN 1 ELSE 0 END, due_at_ms, created_at_ms DESC LIMIT ?",
            (account_id, limit),
        )
        return [dict(row) for row in rows]

    async def complete(self, account_id: str, commitment_id: str) -> bool:
        row = await self.db.fetchone(
            "SELECT 1 FROM commitments WHERE id=? AND account_id=?", (commitment_id, account_id)
        )
        if not row:
            return False
        await self.db.execute(
            "UPDATE commitments SET status='done' WHERE id=? AND account_id=?",
            (commitment_id, account_id),
        )
        await log(self.db, account_id, "user", "commitment.done", "commitment", commitment_id)
        return True

    async def due(self, account_id: str, at: int, horizon_ms: int = 60_000,
                  lookback_ms: int = 24 * 3600 * 1000) -> list[dict]:
        rows = await self.db.fetchall(
            "SELECT id, content, due_at_ms FROM commitments"
            " WHERE account_id=? AND status='open' AND notified_at_ms IS NULL"
            " AND due_at_ms IS NOT NULL AND due_at_ms<=? AND due_at_ms>=?"
            " ORDER BY due_at_ms LIMIT 20",
            (account_id, at + horizon_ms, at - lookback_ms),
        )
        return [dict(row) for row in rows]

    async def mark_notified(self, account_id: str, commitment_id: str, intent_id: str,
                            at: int | None = None) -> None:
        await self.db.execute(
            "UPDATE commitments SET notified_at_ms=?, intent_id=? WHERE id=? AND account_id=?",
            (at or now_ms(), intent_id, commitment_id, account_id),
        )
        await log(self.db, account_id, "system", "commitment.reminded", "commitment", commitment_id)
