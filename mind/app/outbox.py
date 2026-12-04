from __future__ import annotations

import json
import logging

from .bus import MqttBus
from .db import Database
from .ids import now_ms
from .proto.port.v1 import envelope_pb2

log = logging.getLogger("mind.outbox")

MAX_RETRY = 3
RETRY_AFTER_MS = 30 * 1000


class Outbox:
    def __init__(self, db: Database, bus: MqttBus):
        self.db = db
        self.bus = bus

    async def tick(self) -> int:
        ts = now_ms()
        await self.db.execute(
            "UPDATE intents SET status='expired' WHERE status IN ('pending','sent') AND expires_at_ms<?",
            (ts,),
        )
        await self.db.execute(
            "UPDATE intents SET status='failed' WHERE status='sent' AND retry_count>=?", (MAX_RETRY,)
        )
        # ACT 草稿投递后仍需保持 pending 等用户决定；retry_count 用来标记已投递，避免重复推送。
        rows = await self.db.fetchall(
            "SELECT * FROM intents WHERE status='pending' AND scheduled_at_ms<=?"
            " AND (kind<>'ACT' OR retry_count=0) ORDER BY priority DESC, created_at_ms LIMIT 20",
            (ts,),
        )
        retry_rows = await self.db.fetchall(
            "SELECT * FROM intents WHERE status='sent' AND retry_count<? AND sent_at_ms<?"
            " ORDER BY sent_at_ms LIMIT 10",
            (MAX_RETRY, ts - RETRY_AFTER_MS),
        )
        sent = 0
        for row in list(rows) + list(retry_rows):
            sent += await self._send(row, ts)
        return sent

    async def _send(self, row, ts: int) -> int:
        if row["expires_at_ms"] <= ts:
            await self.db.execute("UPDATE intents SET status='expired' WHERE id=?", (row["id"],))
            return 0
        device_id = row["device_id"]
        if not device_id:
            return 0
        presence = await self.db.fetchone("SELECT state FROM presence WHERE device_id=?", (device_id,))
        if not presence or presence["state"] != "online":
            return 0
        kind = getattr(envelope_pb2.Intent, row["kind"], envelope_pb2.Intent.NOTIFY)
        intent = envelope_pb2.Intent(
            kind=kind,
            text=row["text"],
            tone=row["tone"],
            priority=row["priority"],
            expires_at_ms=row["expires_at_ms"],
            dedupe_key=row["dedupe_key"],
            situation_id=row["situation_id"] or "",
            state_id=row["state_id"] or "",
            evidence=json.loads(row["evidence_json"] or "[]"),
            action=row["action"] if "action" in row.keys() else "",
            action_json=row["action_json"] if "action_json" in row.keys() else "",
        )
        message = envelope_pb2.Downstream(
            msg_id=row["id"],
            account_id=row["account_id"],
            device_id=device_id,
            sent_at_ms=ts,
            schema_version=1,
            intent=intent,
        )
        remaining_s = max(1, (row["expires_at_ms"] - ts) // 1000)
        ok = self.bus.publish_down(row["account_id"], device_id, message, remaining_s)
        if not ok:
            return 0
        if row["kind"] == "ACT":
            # 草稿的存活状态由用户确认/取消决定，不能因为“已推送”就变成 sent。
            await self.db.execute(
                "UPDATE intents SET sent_at_ms=?, retry_count=retry_count+1 WHERE id=?",
                (ts, row["id"]),
            )
        else:
            await self.db.execute(
                "UPDATE intents SET status='sent', sent_at_ms=?, retry_count=retry_count+1 WHERE id=?",
                (ts, row["id"]),
            )
        log.info("intent sent id=%s device=%s retry=%s", row["id"], device_id, row["retry_count"] + 1)
        return 1
