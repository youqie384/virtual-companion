from __future__ import annotations

import json
import math

from .db import Database
from .features import FEATURE_WEIGHTS
from .ids import now_ms, ulid

THETA = 0.5


class SituationEngine:
    """标准化聚类 + 漂移检测；特征维度不一致时按缺失维度掩码计算。"""

    def __init__(self, db: Database, theta: float = THETA, alpha: float = 0.05):
        self.db = db
        self.theta = theta
        self.alpha = alpha

    async def ensure_default(self, account_id: str, feature_version: str) -> str:
        row = await self.db.fetchone(
            "SELECT id FROM situations WHERE account_id=? AND id='sit_default'", (account_id,)
        )
        if row:
            return "sit_default"
        ts = now_ms()
        await self.db.execute(
            "INSERT INTO situations(id, account_id, centroid_json, label, weight, sample_count,"
            " last_seen_ms, first_seen_ms, feature_version) VALUES (?,?,?,?,?,?,?,?,?)",
            ("sit_default", account_id, "{}", "默认", 0.6, 0, ts, ts, feature_version),
        )
        await self._ensure_policy("sit_default", account_id)
        return "sit_default"

    async def _ensure_policy(self, situation_id: str, account_id: str) -> None:
        row = await self.db.fetchone(
            "SELECT 1 FROM policies WHERE situation_id=? AND account_id=?", (situation_id, account_id)
        )
        if row:
            return
        await self.db.execute(
            "INSERT INTO policies(situation_id, account_id, weight, silence_until_ms, ignore_streak,"
            " channel_prior, tone_prior, explore_rate, daily_count, updated_at_ms)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                situation_id,
                account_id,
                0.6,
                0,
                0,
                '{"notification":1.0,"speech":0.6,"hint":0.4}',
                '{"gentle":1.0,"concise":0.8,"playful":0.4}',
                0.1,
                0,
                now_ms(),
            ),
        )

    @staticmethod
    def _distance(a: dict, b: dict) -> tuple[float, int]:
        keys = set(a) & set(b)
        if not keys:
            return 0.0, 0
        total = 0.0
        for key in keys:
            weight = FEATURE_WEIGHTS.get(key, 1.0)
            total += weight * (a[key] - b[key]) ** 2
        return math.sqrt(total / len(keys)), len(keys)

    async def assign(self, account_id: str, state: dict) -> str:
        feature_version = state.get("feature_version", "")
        z = state.get("z", {})
        await self.ensure_default(account_id, feature_version)
        rows = await self.db.fetchall(
            "SELECT * FROM situations WHERE account_id=? ORDER BY sample_count DESC", (account_id,)
        )
        best_id = "sit_default"
        best_distance = float("inf")
        for row in rows:
            centroid = json.loads(row["centroid_json"] or "{}")
            if not centroid:
                distance = 0.0
            else:
                distance, overlap = self._distance(z, centroid)
                if overlap == 0:
                    continue
            if distance < best_distance:
                best_distance = distance
                best_id = row["id"]

        if best_distance < self.theta:
            await self._absorb(best_id, account_id, z, state)
            await self._reset_far_streak(account_id)
            return best_id

        streak = await self._bump_far_streak(account_id)
        if streak >= 3:
            new_id = await self._spawn(account_id, z, feature_version)
            await self._reset_far_streak(account_id)
            return new_id
        return best_id

    async def _absorb(self, situation_id: str, account_id: str, z: dict, state: dict) -> None:
        row = await self.db.fetchone(
            "SELECT * FROM situations WHERE id=? AND account_id=?", (situation_id, account_id)
        )
        if not row:
            return
        centroid = json.loads(row["centroid_json"] or "{}")
        if not centroid:
            centroid = dict(z)
        else:
            keys = set(centroid) & set(z)
            for key in keys:
                centroid[key] = (1 - self.alpha) * centroid[key] + self.alpha * z[key]
        ts = state.get("ts_ms", now_ms())
        await self.db.execute(
            "UPDATE situations SET centroid_json=?, sample_count=sample_count+1, last_seen_ms=?,"
            " feature_version=? WHERE id=? AND account_id=?",
            (json.dumps(centroid, ensure_ascii=False), ts, state.get("feature_version", row["feature_version"]),
             situation_id, account_id),
        )

    async def _spawn(self, account_id: str, z: dict, feature_version: str) -> str:
        count = await self.db.fetchone(
            "SELECT COUNT(*) AS c FROM situations WHERE account_id=?", (account_id,)
        )
        new_id = f"sit_{ulid()[-8:].lower()}"
        ts = now_ms()
        await self.db.execute(
            "INSERT INTO situations(id, account_id, centroid_json, label, weight, sample_count,"
            " last_seen_ms, first_seen_ms, feature_version) VALUES (?,?,?,?,?,?,?,?,?)",
            (new_id, account_id, json.dumps(z, ensure_ascii=False), None, 0.5, 1, ts, ts, feature_version),
        )
        await self._ensure_policy(new_id, account_id)
        return new_id

    async def _bump_far_streak(self, account_id: str) -> int:
        key = f"drift_far:{account_id}"
        row = await self.db.fetchone("SELECT v FROM kv WHERE k=?", (key,))
        streak = int(row["v"]) + 1 if row else 1
        await self.db.execute(
            "INSERT INTO kv(k,v) VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
            (key, str(streak)),
        )
        return streak

    async def _reset_far_streak(self, account_id: str) -> None:
        await self.db.execute("DELETE FROM kv WHERE k=?", (f"drift_far:{account_id}",))

    async def merge(self, account_id: str, keep_id: str, merge_id: str) -> None:
        keep = await self.db.fetchone("SELECT * FROM situations WHERE id=? AND account_id=?", (keep_id, account_id))
        other = await self.db.fetchone("SELECT * FROM situations WHERE id=? AND account_id=?", (merge_id, account_id))
        if not keep or not other or keep_id == merge_id:
            return
        a = json.loads(keep["centroid_json"] or "{}")
        b = json.loads(other["centroid_json"] or "{}")
        na, nb = max(keep["sample_count"], 1), max(other["sample_count"], 1)
        keys = set(a) | set(b)
        merged = {}
        for key in keys:
            merged[key] = (a.get(key, 0.0) * na + b.get(key, 0.0) * nb) / (na + nb)
        await self.db.execute(
            "UPDATE situations SET centroid_json=?, sample_count=?, last_seen_ms=MAX(?, COALESCE(last_seen_ms,0)),"
            " weight=? WHERE id=? AND account_id=?",
            (json.dumps(merged, ensure_ascii=False), keep["sample_count"] + other["sample_count"],
             other["last_seen_ms"] or 0, max(keep["weight"], other["weight"]), keep_id, account_id),
        )
        await self.db.execute("UPDATE intents SET situation_id=? WHERE account_id=? AND situation_id=?",
                              (keep_id, account_id, merge_id))
        await self.db.execute("DELETE FROM policies WHERE situation_id=? AND account_id=?",
                              (merge_id, account_id))
        await self.db.execute("DELETE FROM budget_ledger WHERE situation_id=? AND account_id=?",
                              (merge_id, account_id))
        await self.db.execute("DELETE FROM situations WHERE id=? AND account_id=?", (merge_id, account_id))

    async def delete(self, account_id: str, situation_id: str) -> bool:
        if situation_id == "sit_default":
            return False
        row = await self.db.fetchone(
            "SELECT id FROM situations WHERE id=? AND account_id=?", (situation_id, account_id)
        )
        if not row:
            return False
        await self.ensure_default(account_id, "")
        await self.merge(account_id, "sit_default", situation_id)
        return True

    async def rename(self, account_id: str, situation_id: str, label: str) -> None:
        await self.db.execute(
            "UPDATE situations SET label=? WHERE id=? AND account_id=?", (label, situation_id, account_id)
        )

    async def list(self, account_id: str) -> list[dict]:
        rows = await self.db.fetchall(
            "SELECT * FROM situations WHERE account_id=? ORDER BY sample_count DESC", (account_id,)
        )
        return [
            {
                "id": row["id"],
                "label": row["label"],
                "weight": round(row["weight"], 3),
                "sample_count": row["sample_count"],
                "first_seen_ms": row["first_seen_ms"],
                "last_seen_ms": row["last_seen_ms"],
            }
            for row in rows
        ]

    async def closest(self, account_id: str, state: dict) -> str:
        z = state.get("z", {})
        rows = await self.db.fetchall("SELECT * FROM situations WHERE account_id=?", (account_id,))
        best, best_d = "sit_default", float("inf")
        for row in rows:
            centroid = json.loads(row["centroid_json"] or "{}")
            distance = 0.0 if not centroid else self._distance(z, centroid)[0]
            if distance < best_d:
                best, best_d = row["id"], distance
        return best
