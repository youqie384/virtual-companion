from __future__ import annotations

from .db import Database

MIN_SCORE = 0.35
TIE_BREAK = 0.05
RECENT_MS = 5 * 60 * 1000

# 侵入度：分数接近时优先更轻的设备。
INTRUSION = {"wearable": 0.1, "phone": 0.4, "desktop": 0.7, "vehicle": 0.8, "custom": 0.6}


class Routing:
    """多设备仲裁：取加权分 argmax，不广播；分差很小时选侵入度更低的设备。"""

    def __init__(self, db: Database):
        self.db = db

    async def pick(self, account_id: str, situation_id: str | None,
                   required: set[str] | None = None) -> str | None:
        rows = await self.db.fetchall(
            "SELECT d.id, d.form_factor, d.last_seen_ms, COALESCE(p.state,'offline') AS state"
            " FROM devices d LEFT JOIN presence p ON p.device_id=d.id WHERE d.account_id=?",
            (account_id,),
        )
        if not rows:
            return None
        now_row = await self.db.fetchone("SELECT CAST(strftime('%s','now') AS INTEGER)*1000 AS now")
        now = now_row["now"]
        candidates: list[tuple[str, float, float]] = []
        for row in rows:
            caps = await self.db.fetchall(
                "SELECT capability FROM capabilities WHERE device_id=?", (row["id"],)
            )
            cap_set = {item["capability"] for item in caps}
            if required:
                matched = len(required & cap_set)
                if matched == 0:
                    continue
                capability_fit = matched / len(required)
            else:
                capability_fit = 1.0

            response_rate = await self._response_rate(account_id, row["id"], now)
            situation_fit = await self._situation_fit(account_id, row["id"], situation_id)
            presence = 1.0 if row["state"] == "online" else (
                0.4 if row["last_seen_ms"] and now - row["last_seen_ms"] <= RECENT_MS else 0.0
            )
            if presence <= 0:
                continue
            score = (0.35 * capability_fit + 0.30 * situation_fit
                     + 0.20 * response_rate + 0.15 * presence)
            if score >= MIN_SCORE:
                candidates.append((row["id"], score, INTRUSION.get(row["form_factor"], 0.6)))

        if not candidates:
            return None
        candidates.sort(key=lambda item: (-item[1], item[2]))
        best = candidates[0]
        close = [item for item in candidates if best[1] - item[1] <= TIE_BREAK]
        close.sort(key=lambda item: item[2])
        return close[0][0]

    async def _response_rate(self, account_id: str, device_id: str, now: int) -> float:
        feedback = await self.db.fetchone(
            "SELECT COUNT(*) AS total,"
            " SUM(CASE WHEN f.reaction IN (1,2) THEN 1 ELSE 0 END) AS good"
            " FROM feedback f JOIN intents i ON i.id=f.intent_id"
            " WHERE f.account_id=? AND f.device_id=? AND f.ts_ms>=?",
            (account_id, device_id, now - 7 * 86400 * 1000),
        )
        total = feedback["total"] or 0
        return (feedback["good"] or 0) / total if total else 0.5

    async def _situation_fit(self, account_id: str, device_id: str,
                             situation_id: str | None) -> float:
        if not situation_id:
            return 0.5
        fit = await self.db.fetchone(
            "SELECT COUNT(*) AS c FROM intents WHERE account_id=? AND device_id=?"
            " AND situation_id=? AND status='acked'",
            (account_id, device_id, situation_id),
        )
        return min(1.0, (fit["c"] or 0) / 5.0)
