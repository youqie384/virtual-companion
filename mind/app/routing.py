from __future__ import annotations

from .db import Database


class Routing:
    """单设备阶段直通；多设备时按 4.6 的加权分仲裁，不广播。"""

    def __init__(self, db: Database):
        self.db = db

    async def pick(self, account_id: str, situation_id: str | None, required: set[str] | None = None) -> str | None:
        rows = await self.db.fetchall(
            "SELECT d.id, COALESCE(p.state,'offline') AS state FROM devices d"
            " LEFT JOIN presence p ON p.device_id=d.id WHERE d.account_id=?",
            (account_id,),
        )
        online = [row for row in rows if row["state"] == "online"]
        if not online:
            return None
        if len(online) == 1:
            return online[0]["id"]
        best_id, best_score = None, -1.0
        for row in online:
            caps = await self.db.fetchall("SELECT capability FROM capabilities WHERE device_id=?", (row["id"],))
            cap_set = {c["capability"] for c in caps}
            if required and not required.issubset(cap_set | {"notification"}):
                continue
            feedback = await self.db.fetchone(
                "SELECT COUNT(*) AS total, SUM(CASE WHEN f.reaction IN (1,2) THEN 1 ELSE 0 END) AS good"
                " FROM feedback f JOIN intents i ON i.id=f.intent_id"
                " WHERE f.device_id=? AND f.ts_ms>strftime('%s','now')*1000 - 7*86400000",
                (row["id"],),
            )
            total = feedback["total"] or 0
            response_rate = (feedback["good"] or 0) / total if total else 0.5
            situation_fit = 0.5
            if situation_id:
                fit = await self.db.fetchone(
                    "SELECT COUNT(*) AS c FROM intents WHERE account_id=? AND device_id=? AND situation_id=?"
                    " AND status='acked'",
                    (account_id, row["id"], situation_id),
                )
                situation_fit = min(1.0, (fit["c"] or 0) / 5.0)
            capability_fit = 1.0 if not required else 1.0
            score = 0.35 * capability_fit + 0.30 * situation_fit + 0.20 * response_rate + 0.15 * 1.0
            if score > best_score:
                best_id, best_score = row["id"], score
        return best_id
