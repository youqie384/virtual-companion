from __future__ import annotations

import hashlib
import json
import math

from .db import Database
from .ids import now_ms, ulid

WINDOW_MS = 30 * 60 * 1000
TRAIN_DAYS = 7
HOLDOUT_DAYS = 7
MIN_EXPOSURE = 30
MIN_SUPPORT = 3
MIN_HOLDOUT_EXPOSURE = 5
MAX_SIGNAL_WEIGHT = 0.2
MAX_TOTAL_DISCOVERED = 0.4


def _signal_id(account_id: str, event_type: str) -> str:
    digest = hashlib.sha1(f"{account_id}:{event_type}".encode()).hexdigest()[:6]
    return f"sig_{digest}"


def _lift(support: int, exposure: int, replied: int, total: int) -> float:
    p_type = (support + 1) / (exposure + 2)  # Beta(1,1) 先验平滑
    p_base = (replied + 1) / (total + 2)
    return p_type / p_base if p_base > 0 else 0.0


async def _window_has_type(db: Database, account_id: str, start_ms: int, end_ms: int, event_type: str) -> bool:
    row = await db.fetchone(
        "SELECT 1 FROM events WHERE account_id=? AND type=? AND ts_ms BETWEEN ? AND ? LIMIT 1",
        (account_id, event_type, start_ms, end_ms),
    )
    return row is not None


async def run(db: Database, account_id: str, registry=None, at_ms: int | None = None) -> list[dict]:
    """每日离线任务：关联挖掘 + holdout 假发现闸 + 权重注入。"""
    at = at_ms or now_ms()
    train_start = at - (TRAIN_DAYS + HOLDOUT_DAYS) * 86400 * 1000
    holdout_start = at - HOLDOUT_DAYS * 86400 * 1000

    intents = await db.fetchall(
        "SELECT i.id, i.created_at_ms, f.reaction FROM intents i"
        " JOIN feedback f ON f.intent_id = i.id"
        " WHERE i.account_id=? AND i.created_at_ms>=?",
        (account_id, train_start),
    )
    if not intents:
        return []
    replied_total = sum(1 for row in intents if row["reaction"] == 2)
    total = len(intents)
    if total < MIN_EXPOSURE:
        return []

    catalog = await db.fetchall("SELECT type FROM event_catalog WHERE account_id=?", (account_id,))
    results: list[dict] = []
    for row in catalog:
        event_type = row["type"]
        exposure = support = holdout_exposure = holdout_support = 0
        for intent in intents:
            created = intent["created_at_ms"]
            if not await _window_has_type(db, account_id, created - WINDOW_MS, created, event_type):
                continue
            if created >= holdout_start:
                holdout_exposure += 1
                if intent["reaction"] == 2:
                    holdout_support += 1
            else:
                exposure += 1
                if intent["reaction"] == 2:
                    support += 1
        if exposure < MIN_EXPOSURE or support < MIN_SUPPORT:
            continue
        train_lift = _lift(support, exposure, replied_total, total)
        holdout_lift = _lift(holdout_support, holdout_exposure, replied_total, total)
        qualified = train_lift > 1.0 and holdout_exposure >= MIN_HOLDOUT_EXPOSURE and holdout_lift > 1.0
        signal_id = _signal_id(account_id, event_type)
        signature = [event_type]
        weight = min(MAX_SIGNAL_WEIGHT, 0.05 + 0.05 * math.log2(max(train_lift, 1.0) + 1.0))
        status = "active" if qualified else "candidate"

        existing = await db.fetchone(
            "SELECT * FROM signal_candidates WHERE account_id=? AND signature_json=? LIMIT 1",
            (account_id, json.dumps(signature)),
        )
        if existing:
            await db.execute(
                "UPDATE signal_candidates SET support=?, exposure=?, lift=?, status=?, updated_at_ms=? WHERE id=?",
                (support, exposure, round(train_lift, 4), "qualified" if qualified else "training_only",
                 at, existing["id"]),
            )
        else:
            await db.execute(
                "INSERT INTO signal_candidates(id, account_id, signature_json, target, support, exposure,"
                " lift, status, created_at_ms, updated_at_ms) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (ulid(at), account_id, json.dumps(signature), "REPLIED", support, exposure,
                 round(train_lift, 4), "qualified" if qualified else "training_only", at, at),
            )
        if not qualified:
            results.append({"signal_id": signal_id, "type": event_type, "status": "training_only",
                            "lift": round(train_lift, 3)})
            continue

        prior = await db.fetchone(
            "SELECT * FROM signal_weights WHERE account_id=? AND signal_id=?", (account_id, signal_id)
        )
        old_weight = prior["weight"] if prior else 0.0
        if prior:
            await db.execute(
                "UPDATE signal_weights SET weight=?, sample_count=?, status=?, signature_json=?, updated_at_ms=?"
                " WHERE account_id=? AND signal_id=?",
                (weight, exposure, "active", json.dumps(signature), at, account_id, signal_id),
            )
        else:
            await db.execute(
                "INSERT INTO signal_weights(id, account_id, signal_id, signature_json, weight, sample_count,"
                " neg_streak, status, updated_at_ms) VALUES (?,?,?,?,?,?,?,?,?)",
                (ulid(at), account_id, signal_id, json.dumps(signature), weight, exposure, 0, "active", at),
            )
        await db.execute(
            "INSERT INTO signal_weights_history(id, account_id, signal_id, old_weight, new_weight, reason, ts_ms)"
            " VALUES (?,?,?,?,?,?,?)",
            (ulid(at), account_id, signal_id, old_weight, weight, "discovery_holdout", at),
        )
        if registry is not None:
            from .features import DiscoveredSignal

            registry.register(DiscoveredSignal(signal_id, signature))
        results.append({"signal_id": signal_id, "type": event_type, "status": "active",
                        "lift": round(train_lift, 3), "holdout_lift": round(holdout_lift, 3),
                        "weight": round(weight, 3), "support": support, "exposure": exposure})

    await _enforce_total_cap(db, account_id, at)
    return results


async def _enforce_total_cap(db: Database, account_id: str, at: int) -> None:
    rows = await db.fetchall(
        "SELECT * FROM signal_weights WHERE account_id=? AND status='active'", (account_id,)
    )
    total = sum(row["weight"] for row in rows)
    if total <= MAX_TOTAL_DISCOVERED or total <= 0:
        return
    scale = MAX_TOTAL_DISCOVERED / total
    for row in rows:
        new_weight = row["weight"] * scale
        await db.execute("UPDATE signal_weights SET weight=? WHERE id=?", (new_weight, row["id"]))
        await db.execute(
            "INSERT INTO signal_weights_history(id, account_id, signal_id, old_weight, new_weight, reason, ts_ms)"
            " VALUES (?,?,?,?,?,?,?)",
            (ulid(at), account_id, row["signal_id"], row["weight"], new_weight, "total_cap", at),
        )


async def active_signals(db: Database, account_id: str) -> list[dict]:
    rows = await db.fetchall(
        "SELECT signal_id, signature_json, weight, sample_count, status, updated_at_ms FROM signal_weights"
        " WHERE account_id=? AND status='active' ORDER BY weight DESC",
        (account_id,),
    )
    return [
        {
            "signal_id": row["signal_id"],
            "signature": json.loads(row["signature_json"]),
            "weight": round(row["weight"], 3),
            "sample_count": row["sample_count"],
            "updated_at_ms": row["updated_at_ms"],
        }
        for row in rows
    ]
