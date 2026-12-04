from __future__ import annotations

import json

from .db import Database
from .ids import now_ms


async def prediction_lead(db: Database, account_id: str, days: int = 7,
                          lead_ms: int = 10 * 60 * 1000) -> dict:
    """状态突变前 lead_ms 内是否已有决策；以及决策到投递的平均提前量。"""
    since = now_ms() - days * 86400 * 1000
    rows = await db.fetchall(
        "SELECT ts_ms, vector_json FROM states WHERE account_id=? AND ts_ms>=? ORDER BY ts_ms",
        (account_id, since),
    )
    mutations: list[int] = []
    previous = None
    for row in rows:
        try:
            availability = json.loads(row["vector_json"] or "{}").get("availability")
        except json.JSONDecodeError:
            continue
        if previous is not None and availability != previous:
            mutations.append(row["ts_ms"])
        previous = availability

    covered = 0
    for ts in mutations:
        hit = await db.fetchone(
            "SELECT 1 FROM intents WHERE account_id=? AND created_at_ms BETWEEN ? AND ? LIMIT 1",
            (account_id, ts - lead_ms, ts),
        )
        if hit:
            covered += 1

    lead_row = await db.fetchone(
        "SELECT AVG(scheduled_at_ms - created_at_ms) AS lead FROM intents"
        " WHERE account_id=? AND created_at_ms>=? AND scheduled_at_ms>created_at_ms",
        (account_id, since),
    )
    average_lead = int(lead_row["lead"]) if lead_row and lead_row["lead"] is not None else 0
    return {
        "window_days": days,
        "lead_ms": lead_ms,
        "mutations": len(mutations),
        "covered": covered,
        "ratio": round(covered / len(mutations), 4) if mutations else 0.0,
        "average_decision_lead_ms": average_lead,
    }
