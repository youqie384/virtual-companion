from __future__ import annotations

import json
import re

from .db import Database
from .ids import now_ms

MAGIC_RE = re.compile(r"你怎么知道|怎么知道|你居然知道|被你看穿")


async def prediction_lead(db: Database, account_id: str, days: int = 7,
                          lead_ms: int = 10 * 60 * 1000) -> dict:
    """状态突变前 lead_ms 内是否已有决策；以及决策到投递的平均提前量、接话/打扰率与魔法时刻。"""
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

    intent_rows = await db.fetchall(
        "SELECT i.id, (SELECT f.reaction FROM feedback f WHERE f.intent_id=i.id"
        " ORDER BY f.ts_ms DESC LIMIT 1) AS reaction"
        " FROM intents i WHERE i.account_id=? AND i.created_at_ms>=?",
        (account_id, since),
    )
    intent_total = len(intent_rows)
    replied_cnt = sum(1 for r in intent_rows if r["reaction"] in (1, 2))
    disturb_cnt = sum(1 for r in intent_rows if r["reaction"] in (3, 4))

    user_msgs = await db.fetchall(
        "SELECT content FROM messages WHERE account_id=? AND role='user' AND ts_ms>=?",
        (account_id, since),
    )
    magic_moments = sum(1 for r in user_msgs if MAGIC_RE.search(r["content"] or ""))

    return {
        "window_days": days,
        "lead_ms": lead_ms,
        "mutations": len(mutations),
        "covered": covered,
        "ratio": round(covered / len(mutations), 4) if mutations else 0.0,
        "average_decision_lead_ms": average_lead,
        "intent_total_7d": intent_total,
        "reply_rate": round(replied_cnt / intent_total, 4) if intent_total else 0.0,
        "disturb_rate": round(disturb_cnt / intent_total, 4) if intent_total else 0.0,
        "magic_moments_7d": magic_moments,
    }
