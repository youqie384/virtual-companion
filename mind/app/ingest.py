from __future__ import annotations

import collections
import asyncio
import json
import logging
import re
import time
from typing import Awaitable, Callable

from .audit import log as audit
from .bus import MqttBus
from .db import Database
from .ids import now_ms, ulid
from .proto.port.v1 import envelope_pb2
from .registry import Registry

log = logging.getLogger("mind.ingest")

SCHEMA_VERSION = 1
MAX_MESSAGE_BYTES = 1024 * 1024
MAX_BATCH_EVENTS = 250
MAX_ATTR_KEY = 64
MAX_ATTR_VALUE = 1024
MAX_ATTRS_BYTES = 8 * 1024
MAX_LOCAL_CTX = 512
RATE_LIMIT_PER_SEC = 20
WATERMARK_MS = 30 * 60 * 1000
DEDUPE_TTL_MS = 7 * 24 * 3600 * 1000

TYPE_RE = re.compile(r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$")

AfterEvents = Callable[[str, list[str], bool, int], Awaitable[None]]
AfterFeedback = Callable[[str], Awaitable[None]]


def _valid_event(event: envelope_pb2.Event) -> str | None:
    if not TYPE_RE.match(event.type):
        return "bad_event_type"
    if len(event.local_ctx) > MAX_LOCAL_CTX:
        return "local_ctx_too_long"
    total = 0
    for key, value in event.attrs.items():
        if len(key) > MAX_ATTR_KEY or len(value) > MAX_ATTR_VALUE:
            return "attrs_too_long"
        total += len(key) + len(value)
    if total > MAX_ATTRS_BYTES:
        return "attrs_too_large"
    if event.ts_ms and event.ts_ms > now_ms() + 7 * 86400 * 1000:
        return "timestamp_future"
    if not (0.0 <= event.confidence <= 1.0):
        return "bad_confidence"
    return None


class Ingest:
    def __init__(self, db: Database, bus: MqttBus, registry: Registry, settings, after_events: AfterEvents,
                 after_feedback: AfterFeedback | None = None):
        self.db = db
        self.bus = bus
        self.registry = registry
        self.settings = settings
        self.after_events = after_events
        self.after_feedback = after_feedback
        self._rate: dict[str, collections.deque] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def _ack(self, account_id: str, device_id: str, msg_id: str,
             result: envelope_pb2.Ack.Result, reason: str = "") -> None:
        message = envelope_pb2.Downstream(
            msg_id=ulid(),
            account_id=account_id,
            device_id=device_id,
            sent_at_ms=now_ms(),
            schema_version=SCHEMA_VERSION,
            ack=envelope_pb2.Ack(ack_msg_id=msg_id, result=result, reason=reason),
        )
        self.bus.publish_down(account_id, device_id, message, expiry_s=120)

    def _throttled(self, device_id: str) -> bool:
        dq = self._rate.setdefault(device_id, collections.deque())
        now = time.monotonic()
        while dq and now - dq[0] > 1.0:
            dq.popleft()
        dq.append(now)
        return len(dq) > RATE_LIMIT_PER_SEC

    async def handle(self, account_id: str, device_id: str, payload: bytes) -> None:
        # 同一设备的信封严格串行：manifest 必须先于 heartbeat/events 落库
        lock = self._locks.setdefault(device_id, asyncio.Lock())
        async with lock:
            await self._handle(account_id, device_id, payload)

    async def _handle(self, account_id: str, device_id: str, payload: bytes) -> None:
        if len(payload) > MAX_MESSAGE_BYTES:
            log.warning("oversize message from %s", device_id)
            return
        message = envelope_pb2.Upstream()
        try:
            message.ParseFromString(payload)
        except Exception:
            log.warning("bad protobuf from %s", device_id)
            return
        if not message.msg_id:
            return
        acc = message.account_id or account_id
        dev = message.device_id or device_id
        if acc != account_id or dev != device_id:
            self._ack(account_id, device_id, message.msg_id, envelope_pb2.Ack.REJECTED, "identity_mismatch")
            return
        if self._throttled(device_id):
            self._ack(account_id, device_id, message.msg_id, envelope_pb2.Ack.THROTTLED, "rate_limit")
            return
        if message.schema_version > SCHEMA_VERSION:
            self._ack(account_id, device_id, message.msg_id, envelope_pb2.Ack.REJECTED, "schema_too_new")
            return

        acc_row = await self.db.fetchone("SELECT status FROM accounts WHERE id=?", (account_id,))
        if not acc_row or acc_row["status"] != "active":
            self._ack(account_id, device_id, message.msg_id, envelope_pb2.Ack.REJECTED, "account_inactive")
            return
        if getattr(self.settings, "require_device_credential", True):
            cred = await self.db.fetchone(
                "SELECT 1 FROM device_credentials WHERE device_id=? AND account_id=?"
                " AND revoked_at_ms IS NULL",
                (device_id, account_id),
            )
            if not cred:
                self._ack(
                    account_id, device_id, message.msg_id,
                    envelope_pb2.Ack.REJECTED, "unauthorized_device",
                )
                return

        device = await self.db.fetchone("SELECT account_id FROM devices WHERE id=?", (device_id,))
        body = message.WhichOneof("body")
        if device and device["account_id"] != account_id:
            self._ack(account_id, device_id, message.msg_id, envelope_pb2.Ack.REJECTED, "unknown_device")
            return
        if not device and body != "manifest":
            self._ack(account_id, device_id, message.msg_id, envelope_pb2.Ack.REJECTED, "unknown_device")
            return

        duplicate = await self.db.fetchone("SELECT 1 FROM dedupe WHERE msg_id=?", (message.msg_id,))
        if duplicate:
            self._ack(account_id, device_id, message.msg_id, envelope_pb2.Ack.OK, "duplicate")
            return

        if body == "manifest":
            await self.registry.handle_manifest(account_id, device_id, message.manifest, message.device_id)
        elif body == "events":
            reason = await self._handle_events(account_id, device_id, message.events)
            if reason:
                self._ack(account_id, device_id, message.msg_id, envelope_pb2.Ack.REJECTED, reason)
                return
        elif body == "feedback":
            reason = await self._handle_feedback(account_id, device_id, message.feedback)
            if reason:
                self._ack(account_id, device_id, message.msg_id, envelope_pb2.Ack.REJECTED, reason)
                return
        elif body == "heartbeat":
            await self._handle_heartbeat(account_id, device_id, message.heartbeat)
        else:
            self._ack(account_id, device_id, message.msg_id, envelope_pb2.Ack.REJECTED, "empty_body")
            return

        await self.db.execute(
            "INSERT OR IGNORE INTO dedupe(msg_id, account_id, first_seen_ms, expire_ms) VALUES (?,?,?,?)",
            (message.msg_id, account_id, now_ms(), now_ms() + DEDUPE_TTL_MS),
        )
        self._ack(account_id, device_id, message.msg_id, envelope_pb2.Ack.OK)

    async def _handle_events(self, account_id: str, device_id: str,
                             batch: envelope_pb2.EventBatch) -> str | None:
        if len(batch.events) > MAX_BATCH_EVENTS:
            return "batch_too_large"
        for event in batch.events:
            reason = _valid_event(event)
            if reason:
                return reason

        max_row = await self.db.fetchone(
            "SELECT MAX(ts_ms) AS m FROM events WHERE account_id=?", (account_id,)
        )
        latest_ts = max_row["m"] if max_row and max_row["m"] else None
        watermark = (latest_ts - WATERMARK_MS) if latest_ts else (now_ms() - WATERMARK_MS)
        clock_ok = await self.registry.clock_confident(device_id)

        inserted_types: list[str] = []
        realtime = False
        backfill_ts = 0
        for event in batch.events:
            ts = event.ts_ms or now_ms()
            path = "realtime" if clock_ok and ts >= watermark else "backfill"
            if path == "realtime":
                realtime = True
            else:
                backfill_ts = max(backfill_ts, ts)
            await self.db.execute(
                "INSERT OR IGNORE INTO events(id, account_id, device_id, ts_ms, duration_ms, type, attrs_json,"
                " confidence, local_ctx, path, ingested_at_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    event.event_id or ulid(ts),
                    account_id,
                    device_id,
                    ts,
                    max(0, event.duration_ms),
                    event.type,
                    json.dumps(dict(event.attrs), ensure_ascii=False),
                    float(event.confidence or 1.0),
                    event.local_ctx,
                    path,
                    now_ms(),
                ),
            )
            await self._update_catalog(account_id, event, ts)
            if event.type == "sys.probe_config":
                # MED-6：探针配置变更属于合规事件，进入审计链；内容仍留在事件表。
                await audit(self.db, account_id, "device", "probe.config", "probe",
                          dict(event.attrs).get("probe", "")[:64])
            inserted_types.append(event.type)

        if inserted_types:
            await self.after_events(account_id, inserted_types, realtime, backfill_ts)
        return None

    async def _update_catalog(self, account_id: str, event: envelope_pb2.Event, ts: int) -> None:
        row = await self.db.fetchone(
            "SELECT * FROM event_catalog WHERE account_id=? AND type=?", (account_id, event.type)
        )
        attrs = dict(event.attrs)
        stats = json.loads(row["stats_json"] or "{}") if row else {}
        for key, value in attrs.items():
            try:
                numeric = float(value)
            except (TypeError, ValueError):
                continue
            entry = stats.get(key)
            if not isinstance(entry, dict):
                entry = {"min": numeric, "max": numeric}
            else:
                entry["min"] = min(entry["min"], numeric)
                entry["max"] = max(entry["max"], numeric)
            stats[key] = entry
        await self.db.execute(
            "INSERT INTO event_catalog(account_id, type, first_seen_ms, last_seen_ms, count, stats_json)"
            " VALUES (?,?,?,?,1,?) ON CONFLICT(account_id, type) DO UPDATE SET"
            " last_seen_ms=MAX(event_catalog.last_seen_ms, excluded.last_seen_ms),"
            " first_seen_ms=MIN(event_catalog.first_seen_ms, excluded.first_seen_ms),"
            " count=event_catalog.count+1, stats_json=excluded.stats_json",
            (account_id, event.type, ts, ts, json.dumps(stats)),
        )

    async def _handle_feedback(self, account_id: str, device_id: str,
                               feedback: envelope_pb2.Feedback) -> str | None:
        intent = await self.db.fetchone("SELECT * FROM intents WHERE id=?", (feedback.intent_id,))
        if not intent or intent["account_id"] != account_id:
            return "intent_not_owned"
        await self.db.execute(
            "INSERT INTO feedback(id, account_id, intent_id, device_id, reaction, latency_ms, note, ts_ms)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (ulid(), account_id, feedback.intent_id, feedback.device_id or device_id, feedback.reaction,
             min(feedback.latency_ms, 24 * 3600 * 1000), feedback.note[:1024], now_ms()),
        )
        from .learning import Learning  # 避免循环依赖

        await Learning(self.db).consume(account_id, feedback.intent_id, feedback.reaction)
        if self.after_feedback:
            await self.after_feedback(account_id)
        return None

    async def _handle_heartbeat(self, account_id: str, device_id: str,
                                heartbeat: envelope_pb2.Heartbeat) -> None:
        server_now = now_ms()
        await self.db.execute("UPDATE devices SET last_seen_ms=? WHERE id=?", (server_now, device_id))
        await self.registry.mark_clock_confident(device_id)
        offset = int(server_now - heartbeat.device_wall_ms) if heartbeat.device_wall_ms else 0
        message = envelope_pb2.Downstream(
            msg_id=ulid(),
            account_id=account_id,
            device_id=device_id,
            sent_at_ms=server_now,
            schema_version=SCHEMA_VERSION,
            time_sync=envelope_pb2.TimeSync(
                server_wall_ms=server_now,
                echo_device_monotonic_ms=heartbeat.device_monotonic_ms,
                offset_ms=offset,
            ),
        )
        self.bus.publish_down(account_id, device_id, message, expiry_s=120)
