from __future__ import annotations

import json

from .db import Database
from .ids import now_ms
from .proto.port.v1 import envelope_pb2


class Registry:
    def __init__(self, db: Database):
        self.db = db

    async def handle_manifest(self, account_id: str, device_id: str, manifest: envelope_pb2.CapabilityManifest,
                              fw: str = "") -> None:
        ts = now_ms()
        existing = await self.db.fetchone("SELECT id FROM devices WHERE id=?", (device_id,))
        if existing:
            await self.db.execute(
                "UPDATE devices SET account_id=?, form_factor=?, fw=?, last_seen_ms=? WHERE id=?",
                (account_id, manifest.form_factor or "phone", manifest.fw_version or fw, ts, device_id),
            )
        else:
            await self.db.execute(
                "INSERT INTO devices(id, account_id, form_factor, fw, last_seen_ms, clock_confident,"
                " created_at_ms) VALUES (?,?,?,?,?,0,?)",
                (device_id, account_id, manifest.form_factor or "phone", manifest.fw_version or fw, ts, ts),
            )
        await self.db.execute("DELETE FROM capabilities WHERE device_id=?", (device_id,))
        rows = []
        for sensor in manifest.sensors:
            rows.append((device_id, sensor.capability, json.dumps(
                {"sample_hz": sensor.sample_hz, "on_device_model": sensor.on_device_model})))
        for actuator in manifest.actuators:
            rows.append((device_id, actuator.capability, json.dumps(
                {"max_len": actuator.max_len, "interruptible": actuator.interruptible})))
        await self.db.executemany(
            "INSERT OR REPLACE INTO capabilities(device_id, capability, meta_json) VALUES (?,?,?)", rows
        )

    async def set_presence(self, account_id: str, device_id: str, state: str) -> None:
        ts = now_ms()
        await self.db.execute(
            "INSERT INTO presence(device_id, account_id, state, updated_at_ms) VALUES (?,?,?,?)"
            " ON CONFLICT(device_id) DO UPDATE SET state=excluded.state, updated_at_ms=excluded.updated_at_ms,"
            " account_id=excluded.account_id",
            (device_id, account_id, state, ts),
        )
        if state == "online":
            await self.db.execute("UPDATE devices SET last_seen_ms=? WHERE id=?", (ts, device_id))

    async def is_online(self, device_id: str) -> bool:
        row = await self.db.fetchone("SELECT state FROM presence WHERE device_id=?", (device_id,))
        return bool(row and row["state"] == "online")

    async def online_devices(self, account_id: str) -> list[dict]:
        rows = await self.db.fetchall(
            "SELECT d.id, d.form_factor, COALESCE(p.state,'offline') AS state FROM devices d"
            " LEFT JOIN presence p ON p.device_id=d.id WHERE d.account_id=? ORDER BY d.created_at_ms",
            (account_id,),
        )
        return [dict(row) for row in rows if row["state"] == "online"]

    async def mark_clock_confident(self, device_id: str) -> None:
        await self.db.execute("UPDATE devices SET clock_confident=1 WHERE id=?", (device_id,))

    async def clock_confident(self, device_id: str) -> bool:
        row = await self.db.fetchone("SELECT clock_confident FROM devices WHERE id=?", (device_id,))
        return bool(row and row["clock_confident"])

    async def device_caps(self, device_id: str) -> set[str]:
        rows = await self.db.fetchall("SELECT capability FROM capabilities WHERE device_id=?", (device_id,))
        return {row["capability"] for row in rows}
