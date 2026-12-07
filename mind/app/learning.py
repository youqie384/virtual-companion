from __future__ import annotations

import json

from .audit import log
from .db import Database
from .ids import now_ms, ulid

REWARD = {0: -0.2, 1: 0.5, 2: 1.0, 3: -0.6, 4: -1.0}
ALPHA = 0.1
MAX_SIGNAL_WEIGHT = 0.2
MAX_DISCOVERED_TOTAL = 0.4


def _normalize(priors: dict[str, float]) -> dict[str, float]:
    prior = {key: max(0.05, value) for key, value in priors.items()}
    total = sum(prior.values())
    return {key: value / total for key, value in prior.items()} if total else prior


class Learning:
    """Feedback 的唯一消费者：同时更新表达策略、处境权重与信号权重。"""

    def __init__(self, db: Database):
        self.db = db

    async def consume(self, account_id: str, intent_id: str, reaction: int) -> None:
        reward = REWARD.get(reaction, -0.2)
        intent = await self.db.fetchone("SELECT * FROM intents WHERE id=?", (intent_id,))
        if not intent:
            return
        if intent["kind"] != "ACT":
            await self.db.execute("UPDATE intents SET status='acked' WHERE id=?", (intent_id,))

        if reaction in (1, 2):
            done = await self.db.execute(
                "UPDATE commitments SET status='done' WHERE account_id=? AND intent_id=? AND status='open'",
                (account_id, intent_id),
            )
            if done:
                await log(self.db, account_id, "user", "commitment.done", "commitment", intent_id)

        policy = await self.db.fetchone(
            "SELECT * FROM policies WHERE situation_id=? AND account_id=?",
            (intent["situation_id"], account_id),
        )
        if policy:
            weight = max(0.05, min(1.0, policy["weight"] + ALPHA * (reward - policy["weight"])))
            channel_prior = json.loads(policy["channel_prior"])
            tone_prior = json.loads(policy["tone_prior"])
            if intent["channel"] in channel_prior:
                channel_prior[intent["channel"]] += ALPHA * reward
            if intent["tone"] in tone_prior:
                tone_prior[intent["tone"]] += ALPHA * reward
            channel_prior = _normalize(channel_prior)
            tone_prior = _normalize(tone_prior)
            ignore_streak = policy["ignore_streak"] + 1 if reaction == 0 else 0
            silence_until = policy["silence_until_ms"]
            if ignore_streak >= 3:
                weight = max(0.05, weight * 0.5)
                ignore_streak = 0
            if reaction == 4:
                silence_until = now_ms() + 24 * 3600 * 1000
                ignore_streak = 0
                weight = max(0.05, weight * 0.5)
                await log(self.db, account_id, "user", "intent.complained", "intent", intent_id)
            await self.db.execute(
                "UPDATE policies SET weight=?, silence_until_ms=?, ignore_streak=?, channel_prior=?,"
                " tone_prior=?, updated_at_ms=? WHERE situation_id=? AND account_id=?",
                (weight, silence_until, ignore_streak, json.dumps(channel_prior, ensure_ascii=False),
                 json.dumps(tone_prior, ensure_ascii=False), now_ms(), intent["situation_id"], account_id),
            )

        await self.db.execute(
            "UPDATE situations SET weight = 0.9 * weight + 0.1 * ? WHERE id=? AND account_id=?",
            (reward, intent["situation_id"], account_id),
        )

        if intent["state_id"]:
            state = await self.db.fetchone("SELECT vector_json FROM states WHERE id=?", (intent["state_id"],))
            if state:
                signals = json.loads(state["vector_json"]).get("signals_used", [])
                for signal_id in signals:
                    await self._update_signal(account_id, signal_id, reward)

    async def _update_signal(self, account_id: str, signal_id: str, reward: float) -> None:
        row = await self.db.fetchone(
            "SELECT * FROM signal_weights WHERE account_id=? AND signal_id=?", (account_id, signal_id)
        )
        if not row or row["status"] != "active":
            return
        old = row["weight"]
        new = max(0.0, min(MAX_SIGNAL_WEIGHT, old + ALPHA * (reward - old)))
        neg_streak = 0 if reward >= 0 else row["neg_streak"] + 1
        status = row["status"]
        if neg_streak >= 5:
            new = 0.0
            status = "retired"
        await self.db.execute(
            "UPDATE signal_weights SET weight=?, neg_streak=?, status=?, updated_at_ms=?"
            " WHERE account_id=? AND signal_id=?",
            (new, neg_streak, status, now_ms(), account_id, signal_id),
        )
        await self.db.execute(
            "INSERT INTO signal_weights_history(id, account_id, signal_id, old_weight, new_weight, reason, ts_ms)"
            " VALUES (?,?,?,?,?,?,?)",
            (ulid(), account_id, signal_id, old, new, "feedback_ema", now_ms()),
        )
        await self._enforce_cap(account_id)

    async def _enforce_cap(self, account_id: str) -> None:
        rows = await self.db.fetchall(
            "SELECT rowid, signal_id, weight FROM signal_weights WHERE account_id=? AND status='active'",
            (account_id,),
        )
        total = sum(row["weight"] for row in rows)
        if total <= MAX_DISCOVERED_TOTAL or total <= 0:
            return
        scale = MAX_DISCOVERED_TOTAL / total
        for row in rows:
            await self.db.execute(
                "UPDATE signal_weights SET weight=weight*? WHERE rowid=?", (scale, row["rowid"])
            )
        await log(self.db, account_id, "system", "signal.cap_scaled", "signal_weights")
