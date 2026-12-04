from __future__ import annotations

import json

from .audit import log
from .db import Database
from .embeddings import cosine, embed_text, pack, unpack
from .ids import now_ms, ulid


class MemoryStore:
    def __init__(self, db: Database, settings=None):
        self.db = db
        self.settings = settings

    async def add(self, account_id: str, content: str, kind: str = "fact",
                  source_ids: list[str] | None = None,
                  commitment_id: str | None = None) -> str:
        memory_id = ulid()
        embedding = None
        if self.settings is not None:
            embedding = pack(await embed_text(self.settings, content))
        await self.db.execute(
            "INSERT INTO memories(id, account_id, kind, content, source_ids_json, commitment_id,"
            " embedding, created_at_ms) VALUES (?,?,?,?,?,?,?,?)",
            (memory_id, account_id, kind, content[:2000], json.dumps(source_ids or []),
             commitment_id, embedding, now_ms()),
        )
        return memory_id

    async def list(self, account_id: str, limit: int = 50) -> list[dict]:
        rows = await self.db.fetchall(
            "SELECT id, kind, content, created_at_ms FROM memories"
            " WHERE account_id=? AND deleted_at_ms IS NULL ORDER BY created_at_ms DESC LIMIT ?",
            (account_id, limit),
        )
        return [dict(row) for row in rows]

    async def backfill_embeddings(self, limit: int = 50) -> int:
        """为历史记忆补向量；只处理缺失项，避免每次启动重复计算。"""
        if self.settings is None:
            return 0
        rows = await self.db.fetchall(
            "SELECT id, content FROM memories WHERE embedding IS NULL AND deleted_at_ms IS NULL"
            " ORDER BY created_at_ms DESC LIMIT ?",
            (limit,),
        )
        for row in rows:
            vector = await embed_text(self.settings, row["content"])
            await self.db.execute(
                "UPDATE memories SET embedding=? WHERE id=?", (pack(vector), row["id"])
            )
        return len(rows)

    async def search(self, account_id: str, query: str, limit: int = 12) -> list[dict]:
        """按向量相似度取相关记忆；没有向量或查询为空时退回最近记忆。"""
        query = (query or "").strip()
        if not query or self.settings is None:
            return await self.list(account_id, limit)
        rows = await self.db.fetchall(
            "SELECT id, kind, content, created_at_ms, embedding FROM memories"
            " WHERE account_id=? AND deleted_at_ms IS NULL ORDER BY created_at_ms DESC LIMIT 500",
            (account_id,),
        )
        query_vector = await embed_text(self.settings, query)
        scored = []
        for row in rows:
            if not row["embedding"]:
                continue
            score = cosine(query_vector, unpack(row["embedding"]))
            if score > 0:
                scored.append((score, row))
        if not scored:
            return await self.list(account_id, limit)
        scored.sort(key=lambda item: (-item[0], -item[1]["created_at_ms"]))
        return [
            {
                "id": row["id"],
                "kind": row["kind"],
                "content": row["content"],
                "created_at_ms": row["created_at_ms"],
                "score": round(score, 4),
            }
            for score, row in scored[:limit]
        ]

    async def delete(self, account_id: str, memory_id: str) -> bool:
        row = await self.db.fetchone("SELECT id FROM memories WHERE id=? AND account_id=?", (memory_id, account_id))
        if not row:
            return False
        await self.db.execute(
            "UPDATE memories SET deleted_at_ms=? WHERE id=?", (now_ms(), memory_id)
        )
        await log(self.db, account_id, "user", "memory.delete", "memory", memory_id)
        return True

    async def purge(self, before_ms: int | None = None) -> int:
        """tombstone 之后的后台物理删除。"""
        cutoff = before_ms or (now_ms() - 24 * 3600 * 1000)
        return await self.db.execute(
            "DELETE FROM memories WHERE deleted_at_ms IS NOT NULL AND deleted_at_ms<=?", (cutoff,)
        )

    async def soft_delete_account(self, account_id: str) -> None:
        await self.db.execute(
            "UPDATE accounts SET status='deleting', deleted_at_ms=? WHERE id=?", (now_ms(), account_id)
        )
        await log(self.db, account_id, "user", "account.delete", "account", account_id)

    async def purge_expired_accounts(self, now: int | None = None) -> int:
        now = now or now_ms()
        rows = await self.db.fetchall(
            "SELECT id FROM accounts WHERE status='deleting' AND deleted_at_ms IS NOT NULL AND deleted_at_ms<=?",
            (now - 30 * 86400 * 1000,),
        )
        count = 0
        for row in rows:
            account_id = row["id"]
            await self.db.execute(
                "DELETE FROM capabilities WHERE device_id IN"
                " (SELECT id FROM devices WHERE account_id=?)",
                (account_id,),
            )
            for table in (
                "events", "states", "situations", "policies", "intents", "feedback", "memories",
                "commitments", "messages", "conversations", "signal_weights", "signal_candidates",
                "signal_weights_history", "trait_profiles", "preference_seeds", "budget_ledger",
                "presence", "devices", "device_credentials", "event_payload_cache",
                "event_catalog", "dedupe", "policy_decisions", "evaluation_runs",
                "evaluation_consumed", "evaluation_state", "pairing_sessions", "user_sessions",
                "feature_stats", "audit_log",
            ):
                column = "account_id"
                await self.db.execute(f"DELETE FROM {table} WHERE {column}=?", (account_id,))
            for key in (
                f"eval_gate:{account_id}",
                f"eval_last_ms:{account_id}",
                f"discovery_last:{account_id}",
                f"eval_cursor:{account_id}",
            ):
                await self.db.execute("DELETE FROM kv WHERE k=?", (key,))
            await self.db.execute("DELETE FROM accounts WHERE id=?", (account_id,))
            count += 1
        return count
