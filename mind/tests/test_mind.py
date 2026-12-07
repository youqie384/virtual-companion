from __future__ import annotations

import json

import pytest

from fastapi.testclient import TestClient

from mind.app import discovery, pairing, policy as policy_module
from mind.app.api import create_app
from mind.app.config import Settings
from mind.app.db import hash_secret
from mind.app.dialogue import parse_extracted_memories
from mind.app.metrics import prediction_lead
from mind.app.timeparse import parse_due_ms
from mind.app.dialogue import Dialogue
from mind.app.ids import now_ms, ulid
from dataclasses import replace

from mind.app.memory import MemoryStore, parse_reconcile
from mind.app.proto.port.v1 import envelope_pb2
from mind.app.runtime import Runtime


class FakeBus:
    connected = True

    def __init__(self):
        self.published = []

    def publish_down(self, account_id, device_id, message, expiry_s=60):
        self.published.append((account_id, device_id, message))
        return True

    def acks(self):
        return [m.ack for _, _, m in self.published if m.WhichOneof("body") == "ack"]


def settings(tmp_path) -> Settings:
    return Settings(
        db_path=tmp_path / "test.db",
        mqtt_host="127.0.0.1",
        mqtt_port=1883,
        mqtt_use_tls=False,
        mqtt_username=None,
        mqtt_password=None,
        api_host="127.0.0.1",
        api_port=8000,
        dev_token="dev-user-token",
        public_host="10.0.2.2",
        policy_interval_s=300,
        outbox_interval_s=2,
        llm_base_url=None,
        llm_api_key=None,
        llm_model="test",
        tz="Asia/Shanghai",
    )


_active_runtimes: list[Runtime] = []


@pytest.fixture(autouse=True)
async def _close_runtimes():
    yield
    while _active_runtimes:
        rt = _active_runtimes.pop()
        await rt.db.close()


async def make_runtime(tmp_path) -> Runtime:
    rt = Runtime(settings(tmp_path))
    await rt.db.init()
    rt.account_id = await pairing.ensure_dev_account(rt.db, "Asia/Shanghai")
    await rt.situations.ensure_default(rt.account_id, rt.features.version)
    rt.bus = FakeBus()
    rt.ingest.bus = rt.bus
    rt.outbox.bus = rt.bus
    _active_runtimes.append(rt)
    return rt


def upstream(account_id: str, device_id: str, body_field: str, body, msg_id: str | None = None) -> bytes:
    message = envelope_pb2.Upstream(
        msg_id=msg_id or ulid(),
        account_id=account_id,
        device_id=device_id,
        sent_at_ms=now_ms(),
        schema_version=1,
        **{body_field: body},
    )
    return message.SerializeToString()


def manifest_body() -> envelope_pb2.CapabilityManifest:
    return envelope_pb2.CapabilityManifest(
        form_factor="phone",
        fw_version="test",
        sensors=[envelope_pb2.SensorCapability(capability="usage.app")],
        actuators=[envelope_pb2.ActuatorCapability(capability="notification")],
    )


def event(event_type: str, attrs: dict | None = None, ts_ms: int | None = None) -> envelope_pb2.Event:
    return envelope_pb2.Event(
        event_id=ulid(),
        ts_ms=ts_ms or now_ms(),
        type=event_type,
        attrs={k: str(v) for k, v in (attrs or {}).items()},
        confidence=0.9,
    )


async def register_device(rt: Runtime, device_id: str = "dev_test") -> str:
    await rt.db.execute(
        "INSERT OR REPLACE INTO device_credentials(device_id, account_id, credential_hash, issued_at_ms)"
        " VALUES (?,?,?,?)",
        (device_id, rt.account_id, hash_secret(f"cred:{device_id}"), now_ms()),
    )
    await rt.ingest.handle(rt.account_id, device_id,
                           upstream(rt.account_id, device_id, "manifest", manifest_body()))
    await rt.ingest.handle(
        rt.account_id, device_id,
        upstream(rt.account_id, device_id, "heartbeat", envelope_pb2.Heartbeat(
            device_monotonic_ms=1, device_wall_ms=now_ms(), battery_pct=70, queue_depth=0)),
    )
    await rt.registry.set_presence(rt.account_id, device_id, "online")
    return device_id


async def test_manifest_registers_device_and_dedupe(tmp_path):
    rt = await make_runtime(tmp_path)
    await register_device(rt)
    device = await rt.db.fetchone("SELECT * FROM devices WHERE id=?", ("dev_test",))
    assert device is not None
    assert device["clock_confident"] == 1
    caps = await rt.db.fetchall("SELECT capability FROM capabilities WHERE device_id=?", ("dev_test",))
    assert {row["capability"] for row in caps} == {"usage.app", "notification"}

    msg_id = ulid()
    payload = upstream(rt.account_id, "dev_test", "events",
                       envelope_pb2.EventBatch(events=[event("usage.app", {"pkg": "a", "fg_ms": 1})]), msg_id)
    await rt.ingest.handle(rt.account_id, "dev_test", payload)
    await rt.ingest.handle(rt.account_id, "dev_test", payload)
    rows = await rt.db.fetchall("SELECT * FROM events WHERE account_id=?", (rt.account_id,))
    assert len(rows) == 1
    assert len(rt.bus.acks()) == 4  # manifest + heartbeat + 两条事件回执
    assert rt.bus.acks()[-1].result == envelope_pb2.Ack.OK


async def test_probe_config_event_writes_audit(tmp_path):
    """MED-6：探针配置变更必须进 events 且写入审计链，不能因命名冲突静默丢失。"""
    rt = await make_runtime(tmp_path)
    await register_device(rt)
    await rt.ingest.handle(
        rt.account_id, "dev_test",
        upstream(rt.account_id, "dev_test", "events", envelope_pb2.EventBatch(events=[
            event("sys.probe_config", {
                "probe": "audio",
                "key": "probe.audio.enabled",
                "value": "ignored_remote_enable",
            }),
        ])),
    )
    rows = await rt.db.fetchall(
        "SELECT attrs_json FROM events WHERE type='sys.probe_config'"
    )
    assert len(rows) == 1
    assert "ignored_remote_enable" in rows[0]["attrs_json"]
    audit_rows = await rt.db.fetchall(
        "SELECT target_id FROM audit_log WHERE action='probe.config'"
    )
    assert len(audit_rows) == 1
    assert audit_rows[0]["target_id"] == "audio"


async def test_backfill_never_triggers_policy(tmp_path):
    rt = await make_runtime(tmp_path)
    await register_device(rt)
    old = now_ms() - 2 * 3600 * 1000
    await rt.ingest.handle(
        rt.account_id, "dev_test",
        upstream(rt.account_id, "dev_test", "events",
                 envelope_pb2.EventBatch(events=[event("usage.app", {"pkg": "x", "fg_ms": 1000}, ts_ms=old)])),
    )
    backfill = await rt.db.fetchone("SELECT path FROM events ORDER BY ts_ms LIMIT 1")
    assert backfill["path"] == "backfill"
    intents = await rt.db.fetchall("SELECT * FROM intents")
    assert intents == []


async def test_realtime_event_and_state(tmp_path):
    rt = await make_runtime(tmp_path)
    await register_device(rt)
    await rt.ingest.handle(
        rt.account_id, "dev_test",
        upstream(rt.account_id, "dev_test", "events", envelope_pb2.EventBatch(events=[
            event("power.battery", {"pct": 40, "charging": "false"}),
            event("sys.screen", {"on": "true"}),
            event("usage.app", {"pkg": "com.a", "fg_ms": 60000}),
            event("motion.activity", {"activity": "still"}),
        ])),
    )
    state = await rt.world.latest_state(rt.account_id)
    assert state is not None
    assert state["feature_version"] == rt.features.version
    assert 0 <= state["energy"] <= 1
    assert state["evidence"]
    realtime = await rt.db.fetchone("SELECT COUNT(*) AS c FROM events WHERE path='realtime'")
    assert realtime["c"] == 4


async def test_situation_drift_creates_new_cluster(tmp_path):
    rt = await make_runtime(tmp_path)
    base = {"z": {"battery_pct": 0.0, "time_of_day": 0.0}, "ts_ms": now_ms(),
            "feature_version": rt.features.version, "evidence": []}
    sid = await rt.situations.assign(rt.account_id, base)
    assert sid == "sit_default"
    far = {"z": {"battery_pct": 3.0, "time_of_day": 3.0}, "ts_ms": now_ms(),
           "feature_version": rt.features.version, "evidence": []}
    ids = [await rt.situations.assign(rt.account_id, far) for _ in range(3)]
    assert ids[-1] != "sit_default"
    rows = await rt.db.fetchall("SELECT id FROM situations WHERE account_id=?", (rt.account_id,))
    assert len(rows) == 2


async def _make_situation(rt: Runtime, sid: str) -> None:
    await rt.db.execute(
        "INSERT INTO situations(id, account_id, centroid_json, weight, sample_count, first_seen_ms,"
        " feature_version) VALUES (?,?, '{}', 0.6, 0, ?, ?)",
        (sid, rt.account_id, now_ms(), rt.features.version),
    )
    await rt.situations._ensure_policy(sid, rt.account_id)


async def test_budget_caps(tmp_path):
    rt = await make_runtime(tmp_path)
    await register_device(rt)
    state = {"z": {"battery_pct": 0.0}, "ts_ms": now_ms(), "id": "st", "evidence": [],
             "feature_version": rt.features.version}
    for index in range(6):
        sid = f"sit_b{index}"
        await _make_situation(rt, sid)
        intent = await rt.policy.create_intent(rt.account_id, "dev_test", sid, state)
        assert intent is not None
    await _make_situation(rt, "sit_b6")
    assert await rt.policy.create_intent(rt.account_id, "dev_test", "sit_b6", state) is None
    budget = await rt.policy.budget(rt.account_id)
    assert budget["global_used"] == 6


async def test_complained_silences_and_reduces_weight(tmp_path):
    rt = await make_runtime(tmp_path)
    await register_device(rt)
    state = {"z": {}, "ts_ms": now_ms(), "id": "st", "evidence": [], "feature_version": rt.features.version}
    intent = await rt.policy.create_intent(rt.account_id, "dev_test", "sit_default", state)
    policy_before = await rt.db.fetchone("SELECT weight FROM policies WHERE situation_id='sit_default'")
    await rt.ingest.handle(
        rt.account_id, "dev_test",
        upstream(rt.account_id, "dev_test", "feedback", envelope_pb2.Feedback(
            intent_id=intent["id"], device_id="dev_test",
            reaction=envelope_pb2.Feedback.COMPLAINED, latency_ms=800)),
    )
    policy = await rt.db.fetchone("SELECT * FROM policies WHERE situation_id='sit_default'")
    assert policy["silence_until_ms"] > now_ms()
    assert policy["weight"] <= policy_before["weight"]
    feedback = await rt.db.fetchall("SELECT * FROM feedback")
    assert len(feedback) == 1
    again = await rt.policy.create_intent(rt.account_id, "dev_test", "sit_default", state)
    assert again is None


async def test_discovery_requires_holdout_and_caps(tmp_path):
    rt = await make_runtime(tmp_path)
    now = now_ms()
    day = 86400 * 1000
    total = 0
    for day_index in range(14):
        for slot in range(10):
            created = now - (14 - day_index) * day + slot * 3600 * 1000
            intent_id = ulid(created)
            situation_id = f"sit_d{day_index}"
            if slot == 0:
                await _make_situation(rt, situation_id)
            await rt.db.execute(
                "INSERT INTO intents(id, account_id, situation_id, state_id, device_id, kind, text, tone,"
                " channel, priority, expires_at_ms, dedupe_key, evidence_json, status, created_at_ms,"
                " scheduled_at_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (intent_id, rt.account_id, situation_id, None, "dev_test", "NOTIFY", "t", "gentle",
                 "notification", 5, created + 600000, intent_id, "[]", "acked", created, created),
            )
            exposed = slot % 2 == 0
            if exposed:
                await rt.db.execute(
                    "INSERT INTO events(id, account_id, device_id, ts_ms, type, attrs_json, confidence,"
                    " local_ctx, path, ingested_at_ms) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (ulid(created - 600000), rt.account_id, "dev_test", created - 600000,
                     "sys.screen_off", "{}", 1.0, "", "realtime", created - 600000),
                )
            replied = exposed and (day_index % 10 != 9)
            await rt.db.execute(
                "INSERT INTO feedback(id, account_id, intent_id, device_id, reaction, latency_ms, note, ts_ms)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (ulid(created), rt.account_id, intent_id, "dev_test",
                 2 if replied else 0, 1000, "", created + 2000),
            )
            total += 1
    await rt.db.execute(
        "INSERT INTO event_catalog(account_id, type, first_seen_ms, last_seen_ms, count, stats_json)"
        " VALUES (?,?,?,?,?,?) ON CONFLICT(account_id, type) DO NOTHING",
        (rt.account_id, "sys.screen_off", now - 14 * day, now, total, "{}"),
    )
    results = await rt.run_discovery_now()
    signals = await rt.db.fetchall("SELECT * FROM signal_weights WHERE account_id=?", (rt.account_id,))
    assert results
    assert signals
    assert all(row["weight"] <= 0.2 + 1e-6 for row in signals)
    total_weight = sum(row["weight"] for row in signals)
    assert total_weight <= 0.4 + 1e-6
    assert rt.features.version != "fv:" + ""
    assert any(extractor.id.startswith("discovered.") for extractor in rt.features.all())


async def test_discovery_mines_combo_signals(tmp_path, monkeypatch):
    from zoneinfo import ZoneInfo
    from datetime import datetime

    monkeypatch.setattr(discovery, "MIN_EXPOSURE", 5)
    monkeypatch.setattr(discovery, "MIN_SUPPORT", 2)
    monkeypatch.setattr(discovery, "MIN_PATTERN_EXPOSURE", 3)
    monkeypatch.setattr(discovery, "MIN_PATTERN_SUPPORT", 2)
    monkeypatch.setattr(discovery, "MIN_COMBO_BUCKET_SUPPORT", 2)

    rt = await make_runtime(tmp_path)
    now = now_ms()
    day = 86400 * 1000
    tz = ZoneInfo("Asia/Shanghai")

    async def add_event(event_type: str, ts: int) -> None:
        await rt.db.execute(
            "INSERT INTO events(id, account_id, device_id, ts_ms, type, attrs_json, confidence,"
            " local_ctx, path, ingested_at_ms) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (ulid(ts), rt.account_id, "dev_test", ts, event_type, "{}", 1.0, "", "realtime", ts),
        )

    async def add_intent(created: int, reaction: int) -> None:
        intent_id = ulid(created)
        await rt.db.execute(
            "INSERT INTO intents(id, account_id, situation_id, state_id, device_id, kind, text, tone,"
            " channel, priority, expires_at_ms, dedupe_key, evidence_json, status, created_at_ms,"
            " scheduled_at_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (intent_id, rt.account_id, "sit_default", None, "dev_test", "NOTIFY", "t", "gentle",
             "notification", 5, created + 600000, intent_id, "[]", "acked", created, created),
        )
        await rt.db.execute(
            "INSERT INTO feedback(id, account_id, intent_id, device_id, reaction, latency_ms, note, ts_ms)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (ulid(created + 1), rt.account_id, intent_id, "dev_test", reaction, 1000, "", created + 2000),
        )

    for day_index in range(14):
        base = now - (14 - day_index) * day
        for slot, hour in ((0, 10), (1, 14)):
            created = int(datetime.fromtimestamp(base / 1000, tz=tz).replace(
                hour=hour, minute=0, second=0, microsecond=0).timestamp() * 1000)
            await add_event("app.chat", created - 600000)
            await add_event("sys.screen_on", created - 600000)
            await add_intent(created, 2)
        decoy = int(datetime.fromtimestamp(base / 1000, tz=tz).replace(
            hour=18, minute=0, second=0, microsecond=0).timestamp() * 1000)
        await add_event("app.news", decoy - 600000)
        await add_intent(decoy, 0)

    for event_type in ("app.chat", "sys.screen_on", "app.news"):
        await rt.db.execute(
            "INSERT INTO event_catalog(account_id, type, first_seen_ms, last_seen_ms, count, stats_json)"
            " VALUES (?,?,?,?,?,?) ON CONFLICT(account_id, type) DO NOTHING",
            (rt.account_id, event_type, now - 14 * day, now, 30, "{}"),
        )

    results = await rt.run_discovery_now()
    combos = [item for item in results if item.get("kind") == "combo"]
    assert combos, results
    assert {"app.chat", "sys.screen_on"}.issubset(set(combos[0]["signature"]))
    stored = await rt.db.fetchone(
        "SELECT * FROM signal_weights WHERE account_id=? AND signature_json LIKE ?",
        (rt.account_id, "%app.chat%"),
    )
    assert stored is not None
    assert stored["weight"] <= 0.2 + 1e-6


async def test_discovery_mines_periodic_signals(tmp_path, monkeypatch):
    from zoneinfo import ZoneInfo
    from datetime import datetime

    monkeypatch.setattr(discovery, "MIN_EXPOSURE", 5)
    monkeypatch.setattr(discovery, "MIN_SUPPORT", 2)
    monkeypatch.setattr(discovery, "MIN_PATTERN_EXPOSURE", 3)
    monkeypatch.setattr(discovery, "MIN_PATTERN_SUPPORT", 2)

    rt = await make_runtime(tmp_path)
    now = now_ms()
    day = 86400 * 1000
    tz = ZoneInfo("Asia/Shanghai")

    async def add_event(event_type: str, ts: int) -> None:
        await rt.db.execute(
            "INSERT INTO events(id, account_id, device_id, ts_ms, type, attrs_json, confidence,"
            " local_ctx, path, ingested_at_ms) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (ulid(ts), rt.account_id, "dev_test", ts, event_type, "{}", 1.0, "", "realtime", ts),
        )

    async def add_intent(created: int, reaction: int) -> None:
        intent_id = ulid(created)
        await rt.db.execute(
            "INSERT INTO intents(id, account_id, situation_id, state_id, device_id, kind, text, tone,"
            " channel, priority, expires_at_ms, dedupe_key, evidence_json, status, created_at_ms,"
            " scheduled_at_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (intent_id, rt.account_id, "sit_default", None, "dev_test", "NOTIFY", "t", "gentle",
             "notification", 5, created + 600000, intent_id, "[]", "acked", created, created),
        )
        await rt.db.execute(
            "INSERT INTO feedback(id, account_id, intent_id, device_id, reaction, latency_ms, note, ts_ms)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (ulid(created + 1), rt.account_id, intent_id, "dev_test", reaction, 1000, "", created + 2000),
        )

    for day_index in range(14):
        base = now - (14 - day_index) * day
        evening = int(datetime.fromtimestamp(base / 1000, tz=tz).replace(
            hour=21, minute=0, second=0, microsecond=0).timestamp() * 1000)
        await add_event("usage.app", evening - 300000)
        await add_event("usage.app", evening - 60000)
        await add_intent(evening, 2)
        morning = int(datetime.fromtimestamp(base / 1000, tz=tz).replace(
            hour=10, minute=0, second=0, microsecond=0).timestamp() * 1000)
        await add_intent(morning, 0)

    await rt.db.execute(
        "INSERT INTO event_catalog(account_id, type, first_seen_ms, last_seen_ms, count, stats_json)"
        " VALUES (?,?,?,?,?,?) ON CONFLICT(account_id, type) DO NOTHING",
        (rt.account_id, "usage.app", now - 14 * day, now, 30, "{}"),
    )

    results = await rt.run_discovery_now()
    periodic = [item for item in results if item.get("kind") == "periodic"]
    assert periodic, results
    assert any("@daily:21" in item["signature"] for item in periodic)


async def test_discovery_mines_precursor_signals(tmp_path, monkeypatch):
    from zoneinfo import ZoneInfo
    from datetime import datetime

    monkeypatch.setattr(discovery, "MIN_EXPOSURE", 5)
    monkeypatch.setattr(discovery, "MIN_SUPPORT", 2)
    monkeypatch.setattr(discovery, "MIN_PATTERN_EXPOSURE", 3)
    monkeypatch.setattr(discovery, "MIN_PATTERN_SUPPORT", 2)

    rt = await make_runtime(tmp_path)
    now = now_ms()
    day = 86400 * 1000
    half_hour = 30 * 60 * 1000
    tz = ZoneInfo("Asia/Shanghai")

    async def add_event(event_type: str, ts: int) -> None:
        await rt.db.execute(
            "INSERT INTO events(id, account_id, device_id, ts_ms, type, attrs_json, confidence,"
            " local_ctx, path, ingested_at_ms) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (ulid(ts), rt.account_id, "dev_test", ts, event_type, "{}", 1.0, "", "realtime", ts),
        )

    async def add_intent(created: int, reaction: int) -> None:
        intent_id = ulid(created)
        await rt.db.execute(
            "INSERT INTO intents(id, account_id, situation_id, state_id, device_id, kind, text, tone,"
            " channel, priority, expires_at_ms, dedupe_key, evidence_json, status, created_at_ms,"
            " scheduled_at_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (intent_id, rt.account_id, "sit_default", None, "dev_test", "NOTIFY", "t", "gentle",
             "notification", 5, created + 600000, intent_id, "[]", "acked", created, created),
        )
        await rt.db.execute(
            "INSERT INTO feedback(id, account_id, intent_id, device_id, reaction, latency_ms, note, ts_ms)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (ulid(created + 1), rt.account_id, intent_id, "dev_test", reaction, 1000, "", created + 2000),
        )

    start = now - 14 * day
    for day_index in range(14):
        base = int(datetime.fromtimestamp((start + day_index * day) / 1000, tz=tz).replace(
            hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)
        for slot in range(48):
            ts = base + slot * half_hour
            falling = 15 * 2 <= slot < (24 + 9) * 2
            availability = (0.1 + (slot % 3) * 0.02) if falling else (0.5 + (slot % 5) * 0.1)
            await rt.db.execute(
                "INSERT INTO states(id, account_id, ts_ms, vector_json, evidence_json, feature_version,"
                " confidence) VALUES (?,?,?,?,?,?,?)",
                (ulid(ts), rt.account_id, ts, json.dumps({"availability": availability}), "[]", "fv:test", 0.8),
            )
        drop = base + 15 * 60 * 60 * 1000
        await add_event("app.calendar", drop - 300000)
        await add_intent(drop, 2)
        calm = base + 10 * 60 * 60 * 1000
        await add_intent(calm, 0)

    await rt.db.execute(
        "INSERT INTO event_catalog(account_id, type, first_seen_ms, last_seen_ms, count, stats_json)"
        " VALUES (?,?,?,?,?,?) ON CONFLICT(account_id, type) DO NOTHING",
        (rt.account_id, "app.calendar", now - 14 * day, now, 30, "{}"),
    )

    results = await rt.run_discovery_now()
    precursors = [item for item in results if item.get("kind") == "precursor"]
    assert precursors, results
    assert ["app.calendar", "@pre"] == precursors[0]["signature"]


async def test_pairing_flow(tmp_path):
    rt = await make_runtime(tmp_path)
    session = await pairing.create_session(rt.db, rt.account_id)
    claim = await pairing.claim(rt.db, session.token, "dev_pair", "phone", "1.0")
    assert claim["status"] == "pending"
    poll = await pairing.poll(rt.db, claim["poll_token"], "10.0.2.2", 1883)
    assert poll["status"] == "pending"
    assert await pairing.confirm(rt.db, session.id, rt.account_id)
    poll = await pairing.poll(rt.db, claim["poll_token"], "10.0.2.2", 1883)
    assert poll["status"] == "paired"
    assert poll["credential"]
    assert poll["user_token"]
    info = await pairing.verify_device_token(rt.db, poll["credential"])
    assert info["account_id"] == rt.account_id
    user = await pairing.verify_user_token(rt.db, poll["user_token"])
    assert user["account_id"] == rt.account_id
    assert await pairing.poll(rt.db, claim["poll_token"], "10.0.2.2", 1883) == {"status": "expired"}


async def test_dialogue_remembers_explicit_request(tmp_path):
    rt = await make_runtime(tmp_path)
    await rt.dialogue.reply(rt.account_id, "记住我周六要交周报")
    memories = await rt.memory.list(rt.account_id)
    assert len(memories) == 1
    assert "周六" in memories[0]["content"]
    assert memories[0]["layer"] == "long"
    await rt.dialogue.reply(rt.account_id, "记住我周六要交周报")
    assert len(await rt.memory.list(rt.account_id)) == 1


async def test_memory_vector_search_and_context(tmp_path):
    rt = await make_runtime(tmp_path)
    await rt.memory.add(rt.account_id, "周六要交周报")
    await rt.memory.add(rt.account_id, "我喜欢喝美式咖啡")
    await rt.memory.add(rt.account_id, "下周一去上海出差")
    results = await rt.memory.search(rt.account_id, "周报", limit=2)
    assert results[0]["content"] == "周六要交周报"
    context = await rt.dialogue._context(rt.account_id, "周报")
    assert "周六要交周报" in context
    assert "美式咖啡" not in context


async def test_context_always_includes_profile_memories(tmp_path):
    rt = await make_runtime(tmp_path)
    await rt.memory.add(rt.account_id, "我的名字是测试用户。", kind="profile")
    await rt.memory.add(rt.account_id, "周六要交周报")
    context = await rt.dialogue._context(rt.account_id, "你还记得我的名字吗")
    assert context.startswith("关于用户：")
    assert "我的名字是测试用户" in context


def test_parse_extracted_memories():
    raw = '```json\n[{"kind":"preference","content":"喜欢喝美式咖啡"},{"kind":"bad","content":"x"}]\n```'
    items = parse_extracted_memories(raw)
    assert items == [{"kind": "preference", "content": "喜欢喝美式咖啡"}]
    layered = parse_extracted_memories(
        '[{"kind":"fact","layer":"long","importance":0.9,"content":"用户住在杭州"}]'
    )
    assert layered == [{"kind": "fact", "content": "用户住在杭州", "layer": "long", "importance": 0.9}]
    assert parse_extracted_memories("not json") == []


def test_ebbinghaus_retention_decays_by_layer():
    now = 1_000_000_000_000
    short = {"created_at_ms": now, "last_access_ms": now, "stability_days": 1.0}
    long = {"created_at_ms": now, "last_access_ms": now, "stability_days": 100.0}
    assert MemoryStore.retention(short, now) == pytest.approx(1.0)
    assert MemoryStore.retention(short, now + 86_400_000) == pytest.approx(0.3679, abs=1e-3)
    assert MemoryStore.retention(long, now + 86_400_000) > MemoryStore.retention(
        short, now + 86_400_000
    )


async def test_memory_layers_and_retrieval_reinforcement(tmp_path):
    rt = await make_runtime(tmp_path)
    short_id = await rt.memory.add(
        rt.account_id, "今晚想喝热牛奶", layer="short", importance=0.5
    )
    await rt.memory.add(rt.account_id, "我对乳糖不耐受", layer="long", importance=0.9)
    listed = {item["id"]: item for item in await rt.memory.list(rt.account_id)}
    assert listed[short_id]["layer"] == "short"
    assert listed[short_id]["retention"] == pytest.approx(1.0)

    row = await rt.db.fetchone("SELECT * FROM memories WHERE id=?", (short_id,))
    assert rt.memory.retention(row, now_ms() + 3 * 86_400_000) < 0.21

    results = await rt.memory.search(rt.account_id, "热牛奶", limit=5)
    assert any(item["id"] == short_id for item in results)
    row = await rt.db.fetchone(
        "SELECT access_count, stability_days FROM memories WHERE id=?", (short_id,)
    )
    assert row["access_count"] == 1
    assert row["stability_days"] > 0.75 + 2.25 * 0.5


async def test_memory_consolidation_promotes_merges_and_forgets(tmp_path):
    rt = await make_runtime(tmp_path)
    kept = await rt.memory.add(
        rt.account_id, "喜欢喝美式咖啡", layer="short", importance=0.9
    )
    duplicate = await rt.memory.add(
        rt.account_id, "喜欢喝美式咖啡", layer="short", importance=0.4
    )
    faded = await rt.memory.add(
        rt.account_id, "随手记一下今晚吃了面", layer="short", importance=0.1
    )
    await rt.db.execute(
        "UPDATE memories SET last_access_ms=?, stability_days=0.5 WHERE id=?",
        (now_ms() - 30 * 86_400_000, faded),
    )
    await rt.db.execute(
        "UPDATE memories SET created_at_ms=? WHERE id=?",
        (now_ms() - 86_400_000, kept),
    )
    result = await rt.memory.consolidate(rt.account_id)
    assert result == {
        "promoted": 1, "merged": 1, "forgotten": 1, "summarized": 0, "dormant": 0,
    }
    rows = {
        row["id"]: row
        for row in await rt.db.fetchall(
            "SELECT id, layer, deleted_at_ms FROM memories WHERE account_id=?", (rt.account_id,)
        )
    }
    assert rows[kept]["layer"] == "long"
    assert rows[kept]["deleted_at_ms"] is None
    assert rows[duplicate]["deleted_at_ms"] is not None
    assert rows[faded]["deleted_at_ms"] is not None
    assert [item["id"] for item in await rt.memory.list(rt.account_id)] == [kept]


async def test_context_marks_long_and_short_memory(tmp_path):
    rt = await make_runtime(tmp_path)
    await rt.memory.add(rt.account_id, "我对乳糖不耐受", layer="long", importance=0.9)
    await rt.memory.add(rt.account_id, "今晚想喝热牛奶", layer="short", importance=0.6)
    context = await rt.dialogue._context(rt.account_id, "牛奶 乳糖")
    assert "长期记忆：" in context
    assert "短期记忆" in context
    assert "我对乳糖不耐受" in context
    assert "今晚想喝热牛奶" in context


def test_parse_reconcile():
    assert parse_reconcile('{"relation":"update","target":1,"confidence":0.8}') == (
        "update", 1, 0.8,
    )
    assert parse_reconcile("not json") == ("independent", None, 0.0)


def test_active_day_decay_ignores_wall_clock():
    day = 86_400_000
    row = {
        "created_at_ms": 0,
        "last_access_ms": 0,
        "stability_days": 1.0,
        "last_access_day": 3,
    }
    assert MemoryStore.retention(row, 30 * day, active_day=3) == pytest.approx(1.0)
    assert MemoryStore.retention(row, 30 * day, active_day=4) == pytest.approx(0.3679, abs=1e-3)


async def test_long_term_conflict_supersedes_old_fact(tmp_path, monkeypatch):
    rt = await make_runtime(tmp_path)
    old_id = await rt.memory.add(
        rt.account_id, "我喜欢喝美式咖啡", layer="long", importance=0.8
    )
    rt.memory.settings = replace(
        rt.settings,
        llm_base_url="http://llm.invalid",
        llm_embed_model="",
        llm_memory_reconcile=True,
    )

    async def fake_candidates(account_id, content, embedding):
        return [{"id": old_id, "content": "我喜欢喝美式咖啡"}]

    async def fake_reconcile(account_id, content, kind, candidates):
        return "update", old_id, 0.9

    monkeypatch.setattr(rt.memory, "_reconcile_candidates", fake_candidates)
    monkeypatch.setattr(rt.memory, "_llm_reconcile", fake_reconcile)
    new_id = await rt.memory.add(
        rt.account_id, "我现在改喝拿铁了", layer="long", importance=0.8
    )
    rows = {
        row["id"]: row
        for row in await rt.db.fetchall(
            "SELECT id, valid_to_ms, superseded_by FROM memories WHERE account_id=?",
            (rt.account_id,),
        )
    }
    assert rows[old_id]["valid_to_ms"] is not None
    assert rows[old_id]["superseded_by"] == new_id
    assert [item["id"] for item in await rt.memory.list(rt.account_id)] == [new_id]
    results = await rt.memory.search(rt.account_id, "美式咖啡", limit=10)
    assert all(item["id"] != old_id for item in results)


async def test_long_term_duplicate_reuses_existing(tmp_path, monkeypatch):
    rt = await make_runtime(tmp_path)
    old_id = await rt.memory.add(
        rt.account_id, "我喜欢喝美式咖啡", layer="long", importance=0.8
    )
    rt.memory.settings = replace(
        rt.settings,
        llm_base_url="http://llm.invalid",
        llm_embed_model="",
        llm_memory_reconcile=True,
    )

    async def fake_candidates(account_id, content, embedding):
        return [{"id": old_id, "content": "我喜欢喝美式咖啡"}]

    async def fake_reconcile(account_id, content, kind, candidates):
        return "duplicate", old_id, 0.95

    monkeypatch.setattr(rt.memory, "_reconcile_candidates", fake_candidates)
    monkeypatch.setattr(rt.memory, "_llm_reconcile", fake_reconcile)
    duplicate_id = await rt.memory.add(
        rt.account_id, "我平时都喝美式咖啡", layer="long", importance=0.7
    )
    assert duplicate_id == old_id
    count = await rt.db.fetchone(
        "SELECT COUNT(*) AS n, MAX(evidence_count) AS evidence FROM memories WHERE account_id=?",
        (rt.account_id,),
    )
    assert count["n"] == 1
    assert count["evidence"] == 2


async def test_hybrid_search_uses_keyword_when_vector_missing(tmp_path):
    rt = await make_runtime(tmp_path)
    target = await rt.memory.add(rt.account_id, "周六要交周报", layer="long")
    await rt.memory.add(rt.account_id, "我喜欢喝美式咖啡", layer="long")
    await rt.db.execute("UPDATE memories SET embedding=NULL WHERE id=?", (target,))
    results = await rt.memory.search(rt.account_id, "周报", limit=5)
    assert results[0]["id"] == target


async def test_long_term_dormant_then_revived_by_search(tmp_path):
    rt = await make_runtime(tmp_path)
    memory_id = await rt.memory.add(
        rt.account_id, "我的高中在南京一中", layer="long", importance=0.3,
        stability_days=0.5,
    )
    await rt.db.execute(
        "UPDATE memories SET last_access_ms=? WHERE id=?",
        (now_ms() - 30 * 86_400_000, memory_id),
    )
    result = await rt.memory.consolidate(rt.account_id)
    assert result["dormant"] == 1
    assert memory_id not in [item["id"] for item in await rt.memory.list(rt.account_id)]
    results = await rt.memory.search(rt.account_id, "南京一中", limit=5)
    assert any(item["id"] == memory_id for item in results)
    row = await rt.db.fetchone("SELECT dormant_at_ms FROM memories WHERE id=?", (memory_id,))
    assert row["dormant_at_ms"] is None


async def test_llm_sleep_consolidation_summarizes_short(tmp_path, monkeypatch):
    rt = await make_runtime(tmp_path)
    ids = [
        await rt.memory.add(rt.account_id, "正在准备蓝桥杯", layer="short", importance=0.6)
        for _ in range(3)
    ]
    rt.memory.settings = replace(
        rt.settings,
        llm_base_url="http://llm.invalid",
        llm_embed_model="",
        llm_memory_summarize=True,
    )

    async def fake_summary(account_id, cluster):
        return {
            "kind": "fact",
            "content": "正在准备蓝桥杯，每天刷算法题",
            "importance": 0.8,
            "confidence": 0.9,
        }

    monkeypatch.setattr(rt.memory, "_llm_summarize_cluster", fake_summary)
    result = await rt.memory.consolidate(rt.account_id)
    assert result["summarized"] == 3
    rows = await rt.db.fetchall(
        "SELECT id, layer, content, valid_to_ms FROM memories WHERE account_id=?",
        (rt.account_id,),
    )
    for memory_id in ids:
        row = next(item for item in rows if item["id"] == memory_id)
        assert row["valid_to_ms"] is not None
    summary = [item for item in rows if item["layer"] == "long" and item["valid_to_ms"] is None]
    assert len(summary) == 1
    assert "蓝桥杯" in summary[0]["content"]


async def test_conversation_rolling_summary(tmp_path):
    rt = await make_runtime(tmp_path)
    conv_id = await rt.dialogue._conversation(rt.account_id)
    base = now_ms()
    for index in range(45):
        await rt.db.execute(
            "INSERT INTO messages(id, conversation_id, account_id, role, content, ts_ms)"
            " VALUES (?,?,?,?,?,?)",
            (ulid(base + index), conv_id, rt.account_id,
             "user" if index % 2 == 0 else "assistant", f"消息{index}", base + index),
        )
    await rt.dialogue._maybe_summarize(rt.account_id, conv_id)
    row = await rt.db.fetchone(
        "SELECT summary, through_ms FROM conversation_summaries WHERE conversation_id=?",
        (conv_id,),
    )
    assert row is not None
    assert "消息" in row["summary"]
    assert row["through_ms"] > 0


async def test_memory_recall_eval_regression(tmp_path):
    rt = await make_runtime(tmp_path)
    cases = [
        ("周六要交周报", "周报"),
        ("我喜欢喝美式咖啡", "美式咖啡"),
        ("下周一去上海出差", "上海出差"),
        ("我的猫叫团子", "团子"),
        ("每周三晚上健身", "健身"),
        ("我在准备蓝桥杯", "蓝桥杯"),
        ("妈妈生日是十月十二", "生日"),
        ("我用小米15 Pro", "小米"),
        ("最近在学云原生", "云原生"),
        ("周五下午三点开会", "开会"),
    ]
    ids = {}
    for content, _ in cases:
        ids[content] = await rt.memory.add(rt.account_id, content, layer="long")
    hits = 0
    for content, query in cases:
        results = await rt.memory.search(rt.account_id, query, limit=5)
        if any(item["id"] == ids[content] for item in results):
            hits += 1
    assert hits / len(cases) >= 0.8


def test_parse_profile_cards_and_redaction():
    from mind.app.profile_builder import parse_profile_cards, redact_text

    raw = '```json\n[{"category":"作息","insight":"通常晚上学习到十一点","evidence":"短信时间","confidence":0.8},{"category":"x","insight":""}]\n```'
    cards = parse_profile_cards(raw)
    assert len(cards) == 1
    assert cards[0]["category"] == "作息"
    assert parse_profile_cards("not json") == []
    assert "13800138000" not in redact_text("联系我 13800138000")
    assert "***" in redact_text("卡号 6222021234567890")


async def test_llm_memory_extraction_stores_and_dedupes(tmp_path, monkeypatch):
    rt = await make_runtime(tmp_path)

    async def fake_extract(account_id: str, text: str):
        return [{"kind": "preference", "content": "喜欢喝美式咖啡"}]

    monkeypatch.setattr(rt.dialogue, "_llm_extract", fake_extract)
    await rt.dialogue._extract_memories(rt.account_id, "我平时都喝美式")
    memories = await rt.memory.list(rt.account_id)
    assert len(memories) == 1
    assert memories[0]["kind"] == "preference"
    await rt.dialogue._extract_memories(rt.account_id, "我平时都喝美式")
    assert len(await rt.memory.list(rt.account_id)) == 1


def test_parse_due_ms():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    now = int(datetime(2026, 12, 4, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai")).timestamp() * 1000)
    tomorrow = parse_due_ms("提醒我明天下午3点开会", "Asia/Shanghai", now)
    assert datetime.fromtimestamp(tomorrow / 1000, ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M") == (
        "2026-12-05 15:00"
    )
    later = parse_due_ms("提醒我20分钟后喝水", "Asia/Shanghai", now)
    assert later == now + 20 * 60 * 1000
    clock = parse_due_ms("提醒我下午3:30", "Asia/Shanghai", now)
    assert datetime.fromtimestamp(clock / 1000, ZoneInfo("Asia/Shanghai")).strftime("%H:%M") == "15:30"
    assert parse_due_ms("提醒我明天交周报", "Asia/Shanghai", now) is None


async def test_dialogue_creates_act_draft(tmp_path):
    rt = await make_runtime(tmp_path)
    await register_device(rt)
    await rt.dialogue.reply(rt.account_id, "提醒我明天下午3点开会")
    assert await rt.db.fetchall("SELECT * FROM commitments") == []
    intent = await rt.db.fetchone("SELECT * FROM intents WHERE kind='ACT'")
    assert intent is not None
    assert intent["action"] == "commitment.create"
    payload = json.loads(intent["action_json"])
    assert payload["content"] == "明天下午3点开会"
    assert payload["due_at_ms"] is not None
    assert await rt.memory.list(rt.account_id) == []

    await rt.outbox.tick()
    downstream = [m for _, _, m in rt.bus.published if m.WhichOneof("body") == "intent"]
    assert downstream and downstream[-1].intent.action == "commitment.create"
    assert json.loads(downstream[-1].intent.action_json)["content"] == "明天下午3点开会"

    await rt.dialogue.reply(rt.account_id, "提醒我明天下午3点开会")
    assert len(await rt.db.fetchall("SELECT * FROM intents WHERE kind='ACT'")) == 2


async def test_due_commitment_creates_reminder_once(tmp_path):
    rt = await make_runtime(tmp_path)
    await _add_routing_device(rt, "dev_phone", "phone", ("notification",))
    due = now_ms() - 60_000
    commitment_id = await rt.commitments.create(rt.account_id, "交周报", due)
    assert await rt.run_due_commitments() == 1
    intent = await rt.db.fetchone("SELECT * FROM intents ORDER BY created_at_ms DESC LIMIT 1")
    assert intent["text"].startswith("提醒你：")
    saved = await rt.db.fetchone("SELECT * FROM commitments WHERE id=?", (commitment_id,))
    assert saved["notified_at_ms"] is not None
    assert saved["intent_id"] == intent["id"]
    assert await rt.run_due_commitments() == 0

    await rt.ingest.handle(
        rt.account_id, "dev_phone",
        upstream(rt.account_id, "dev_phone", "feedback", envelope_pb2.Feedback(
            intent_id=intent["id"], device_id="dev_phone",
            reaction=envelope_pb2.Feedback.OPENED, latency_ms=500)),
    )
    done = await rt.db.fetchone("SELECT status FROM commitments WHERE id=?", (commitment_id,))
    assert done["status"] == "done"


async def test_memory_and_dialogue_fallback(tmp_path):
    rt = await make_runtime(tmp_path)
    memory_id = await rt.memory.add(rt.account_id, "周六要交周报")
    assert len(await rt.memory.list(rt.account_id)) == 1
    assert await rt.memory.delete(rt.account_id, memory_id)
    assert await rt.memory.list(rt.account_id) == []
    dialogue = Dialogue(rt.db, rt.settings)
    result = await dialogue.reply(rt.account_id, "你好")
    assert "在的" in result["reply"]
    history = await dialogue.history(rt.account_id)
    assert len(history) == 2


async def _add_proposal(rt: Runtime, ts: int, reaction: int, situation_id: str = "sit_default") -> str:
    decision_id = ulid(ts)
    intent_id = ulid(ts + 1)
    await rt.db.execute(
        "INSERT INTO policy_decisions(id, account_id, ts_ms, situation_id, state_id, device_id, proposed,"
        " reason, score, availability, intent_id) VALUES (?,?,?,?,?,?,1,'intent_created',0.6,'open',?)",
        (decision_id, rt.account_id, ts, situation_id, "st", "dev_test", intent_id),
    )
    await rt.db.execute(
        "INSERT INTO intents(id, account_id, situation_id, state_id, device_id, kind, text, tone, channel,"
        " priority, expires_at_ms, dedupe_key, evidence_json, status, created_at_ms, scheduled_at_ms)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (intent_id, rt.account_id, situation_id, "st", "dev_test", "NOTIFY", "测试提案", "gentle",
         "notification", 5, ts + 600000, intent_id, "[]", "acked", ts, ts),
    )
    await rt.db.execute(
        "INSERT INTO feedback(id, account_id, intent_id, device_id, reaction, latency_ms, note, ts_ms)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (ulid(ts + 2), rt.account_id, intent_id, "dev_test", reaction, 1000, "", ts + 2000),
    )
    return intent_id


async def _add_silent(rt: Runtime, ts: int, reason: str = "below_gate") -> str:
    decision_id = ulid(ts)
    await rt.db.execute(
        "INSERT INTO policy_decisions(id, account_id, ts_ms, situation_id, state_id, device_id, proposed,"
        " reason, score, availability) VALUES (?,?,?,?,?,?,0,?,0.1,'open')",
        (decision_id, rt.account_id, ts, "sit_default", "st", "dev_test", reason),
    )
    return decision_id


async def _add_need(rt: Runtime, ts: int) -> None:
    await rt.db.execute(
        "INSERT INTO messages(id, conversation_id, account_id, role, content, ts_ms) VALUES (?,?,?,?,?,?)",
        (ulid(ts), "conv_test", rt.account_id, "user", "帮我看看明天的安排", ts),
    )


async def test_policy_logs_below_gate_decision(tmp_path, monkeypatch):
    monkeypatch.setattr(policy_module, "EXPLORE_UNDER_GATE", 0.0)
    rt = await make_runtime(tmp_path)
    await register_device(rt)
    await rt.db.execute(
        "INSERT INTO kv(k,v) VALUES ('eval_gate:acc_dev','0.9') ON CONFLICT(k) DO UPDATE SET v=excluded.v"
    )
    state = {"z": {}, "ts_ms": now_ms(), "id": "st", "evidence": [],
             "feature_version": rt.features.version, "availability": "open"}
    assert await rt.policy.decide(rt.account_id, "dev_test", "sit_default", state) is None
    row = await rt.db.fetchone("SELECT * FROM policy_decisions ORDER BY ts_ms DESC LIMIT 1")
    assert row["proposed"] == 0
    assert row["reason"] == "below_gate"


async def test_policy_explores_under_gate(tmp_path, monkeypatch):
    rt = await make_runtime(tmp_path)
    await register_device(rt)
    await rt.db.execute(
        "INSERT INTO kv(k,v) VALUES ('eval_gate:acc_dev','0.9') ON CONFLICT(k) DO UPDATE SET v=excluded.v"
    )
    monkeypatch.setattr(policy_module, "EXPLORE_UNDER_GATE", 1.0)
    monkeypatch.setattr(policy_module.random, "random", lambda: 0.0)
    state = {"z": {}, "ts_ms": now_ms(), "id": "st", "evidence": [],
             "feature_version": rt.features.version, "availability": "open"}
    intent = await rt.policy.decide(rt.account_id, "dev_test", "sit_default", state)
    assert intent is not None
    row = await rt.db.fetchone("SELECT * FROM policy_decisions ORDER BY ts_ms DESC LIMIT 1")
    assert row["proposed"] == 1
    assert row["reason"] == "explore_under_gate"


async def test_cautious_decision_schedules_delivery(tmp_path, monkeypatch):
    rt = await make_runtime(tmp_path)
    await register_device(rt)
    await rt.db.execute(
        "INSERT INTO kv(k,v) VALUES ('eval_gate:acc_dev','0.0') ON CONFLICT(k) DO UPDATE SET v=excluded.v"
    )
    monkeypatch.setattr(policy_module.random, "random", lambda: 0.0)
    state = {"z": {}, "ts_ms": now_ms(), "id": "st", "evidence": [],
             "feature_version": rt.features.version, "availability": "cautious"}
    intent = await rt.policy.decide(rt.account_id, "dev_test", "sit_default", state)
    assert intent is not None
    row = await rt.db.fetchone("SELECT * FROM intents WHERE id=?", (intent["id"],))
    assert row["scheduled_at_ms"] > row["created_at_ms"]
    assert row["scheduled_at_ms"] - row["created_at_ms"] == policy_module.DEFER_CAUTIOUS_MS
    assert row["expires_at_ms"] == row["scheduled_at_ms"] + policy_module.INTENT_TTL_MS
    await rt.outbox.tick()
    assert not [m for _, _, m in rt.bus.published if m.WhichOneof("body") == "intent"]


async def test_prediction_lead_metric(tmp_path):
    rt = await make_runtime(tmp_path)
    now = now_ms()
    await rt.db.execute(
        "INSERT INTO states(id, account_id, ts_ms, vector_json, feature_version, confidence)"
        " VALUES (?,?,?,?,?,?)",
        (ulid(now - 20 * 60_000), rt.account_id, now - 20 * 60_000,
         json.dumps({"availability": "open"}), rt.features.version, 0.8),
    )
    await rt.db.execute(
        "INSERT INTO states(id, account_id, ts_ms, vector_json, feature_version, confidence)"
        " VALUES (?,?,?,?,?,?)",
        (ulid(now - 5 * 60_000), rt.account_id, now - 5 * 60_000,
         json.dumps({"availability": "cautious"}), rt.features.version, 0.8),
    )
    await rt.db.execute(
        "INSERT INTO intents(id, account_id, situation_id, device_id, kind, text, tone, channel,"
        " priority, expires_at_ms, dedupe_key, evidence_json, status, created_at_ms, scheduled_at_ms)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (ulid(now - 10 * 60_000), rt.account_id, "sit_default", "dev_test", "NOTIFY", "提前决策",
         "gentle", "notification", 5, now, "m", "[]", "pending",
         now - 10 * 60_000, now - 6 * 60_000),
    )
    result = await prediction_lead(rt.db, rt.account_id)
    assert result["mutations"] == 1
    assert result["covered"] == 1
    assert result["ratio"] == 1.0
    assert result["average_decision_lead_ms"] == 4 * 60_000


async def test_evaluation_confusion_matrix(tmp_path):
    rt = await make_runtime(tmp_path)
    now = now_ms()
    for index in range(3):
        await _add_proposal(rt, now - 3600_000 + index * 1000, 2)
    await _add_proposal(rt, now - 3600_000 + 5000, 3)

    silent_ts = now - 1800_000
    await _add_silent(rt, silent_ts)
    await _add_silent(rt, silent_ts + 60_000)
    await _add_silent(rt, silent_ts + 120_000)
    await _add_need(rt, silent_ts + 5 * 60 * 1000)  # 只归因给最近一次静默决策

    result = await rt.evaluation.run(rt.account_id)
    assert (result["cd"], result["fa"], result["mn"], result["nr"]) == (3, 1, 1, 2)
    assert result["precision"] == pytest.approx(0.75)
    assert result["recall"] == pytest.approx(0.75)
    assert result["f1"] == pytest.approx(0.75)
    assert result["gate_before"] == result["gate_after"]


async def test_evaluation_raises_gate_on_false_alarms(tmp_path):
    rt = await make_runtime(tmp_path)
    now = now_ms()
    await _add_proposal(rt, now - 3600_000, 2)
    for index in range(7):
        await _add_proposal(rt, now - 3500_000 + index * 1000, 3)
    result = await rt.evaluation.run(rt.account_id)
    assert result["precision"] < 0.3
    assert result["gate_after"] == pytest.approx(0.40)
    gate = await rt.evaluation.gate(rt.account_id)
    assert gate == pytest.approx(0.40)
    runs = await rt.evaluation.history(rt.account_id)
    assert runs and runs[0]["details"]["gate_reason"] == "low_precision"


async def test_evaluation_lowers_gate_on_missed_needs(tmp_path):
    rt = await make_runtime(tmp_path)
    now = now_ms()
    for index in range(8):
        await _add_proposal(rt, now - 7200_000 + index * 1000, 2)
    for index in range(10):
        silent_ts = now - 4 * 3600_000 + index * 20 * 60_000
        await _add_silent(rt, silent_ts)
        await _add_need(rt, silent_ts + 5 * 60 * 1000)
    result = await rt.evaluation.run(rt.account_id)
    assert result["recall"] < 0.5
    assert result["precision"] == pytest.approx(1.0)
    assert result["gate_after"] == pytest.approx(0.25)


async def test_evaluation_ignores_budget_silence(tmp_path):
    rt = await make_runtime(tmp_path)
    now = now_ms()
    await _add_silent(rt, now - 600_000, reason="budget_cap")
    await _add_need(rt, now - 300_000)
    result = await rt.evaluation.run(rt.account_id)
    assert result["mn"] == 0
    assert result["nr"] == 0


async def test_evaluation_consumes_incrementally(tmp_path):
    rt = await make_runtime(tmp_path)
    now = now_ms()
    for index in range(4):
        await _add_proposal(rt, now - 3600_000 + index * 1000, 2)
    first = await rt.evaluation.run(rt.account_id)
    assert first["delta"]["cd"] == 4
    assert (first["cd"], first["fa"]) == (4, 0)

    second = await rt.evaluation.run(rt.account_id)
    assert second["delta"] == {"cd": 0, "fa": 0, "mn": 0, "nr": 0, "unseen": 0}
    assert second["gate_after"] == first["gate_after"]
    consumed = await rt.db.fetchone("SELECT COUNT(*) AS c FROM evaluation_consumed")
    assert consumed["c"] == 4

    for index in range(4):
        await _add_proposal(rt, now - 1800_000 + index * 1000, 2)
    third = await rt.evaluation.run(rt.account_id)
    assert third["delta"]["cd"] == 4
    assert third["cd"] == 8


async def test_expired_without_delivery_is_unseen(tmp_path):
    rt = await make_runtime(tmp_path)
    now = now_ms()
    expired = now - 60_000
    unseen_decision = ulid(expired)
    unseen_intent = ulid(expired + 1)
    await rt.db.execute(
        "INSERT INTO policy_decisions(id, account_id, ts_ms, situation_id, state_id, device_id, proposed,"
        " reason, score, availability, intent_id) VALUES (?,?,?,?,?,?,1,'intent_created',0.6,'open',?)",
        (unseen_decision, rt.account_id, expired, "sit_default", "st", "dev_test", unseen_intent),
    )
    await rt.db.execute(
        "INSERT INTO intents(id, account_id, situation_id, state_id, device_id, kind, text, tone, channel,"
        " priority, expires_at_ms, dedupe_key, evidence_json, status, created_at_ms, scheduled_at_ms)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (unseen_intent, rt.account_id, "sit_default", "st", "dev_test", "NOTIFY", "过期提案", "gentle",
         "notification", 5, expired + 600, unseen_intent, "[]", "expired", expired, expired),
    )
    sent_decision = ulid(expired + 10)
    sent_intent = ulid(expired + 11)
    await rt.db.execute(
        "INSERT INTO policy_decisions(id, account_id, ts_ms, situation_id, state_id, device_id, proposed,"
        " reason, score, availability, intent_id) VALUES (?,?,?,?,?,?,1,'intent_created',0.6,'open',?)",
        (sent_decision, rt.account_id, expired + 10, "sit_default", "st", "dev_test", sent_intent),
    )
    await rt.db.execute(
        "INSERT INTO intents(id, account_id, situation_id, state_id, device_id, kind, text, tone, channel,"
        " priority, expires_at_ms, dedupe_key, evidence_json, status, created_at_ms, sent_at_ms,"
        " scheduled_at_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (sent_intent, rt.account_id, "sit_default", "st", "dev_test", "NOTIFY", "已投递提案", "gentle",
         "notification", 5, expired + 600, sent_intent, "[]", "expired", expired + 10, expired + 20,
         expired + 10),
    )
    result = await rt.evaluation.run(rt.account_id)
    assert result["delta"]["unseen"] == 1
    assert result["delta"]["fa"] == 1


async def test_reset_gate_is_persistent(tmp_path):
    rt = await make_runtime(tmp_path)
    now = now_ms()
    await _add_proposal(rt, now - 3600_000, 2)
    for index in range(7):
        await _add_proposal(rt, now - 3500_000 + index * 1000, 3)
    raised = await rt.evaluation.run(rt.account_id)
    assert raised["gate_after"] > 0.30

    gate = await rt.evaluation.reset_gate(rt.account_id)
    assert gate == pytest.approx(0.30)
    again = await rt.evaluation.run(rt.account_id)
    assert again["gate_after"] == pytest.approx(0.30)
    assert again["delta"] == {"cd": 0, "fa": 0, "mn": 0, "nr": 0, "unseen": 0}


async def test_purge_removes_evaluation_residue(tmp_path):
    rt = await make_runtime(tmp_path)
    now = now_ms()
    await rt.db.execute(
        "INSERT INTO policy_decisions(id, account_id, ts_ms, proposed, reason, score)"
        " VALUES (?,?,?,0,'below_gate',0.1)",
        (ulid(now), rt.account_id, now),
    )
    await rt.db.execute(
        "INSERT INTO evaluation_runs(id, account_id, ts_ms, window_days, episodes, cd, fa, mn, nr,"
        " precision, recall, f1, accuracy, false_alarm_rate, gate_before, gate_after)"
        " VALUES (?,?,?,14,0,0,0,0,0,0,0,0,0,0,0.3,0.3)",
        (ulid(now + 1), rt.account_id, now),
    )
    await rt.db.execute(
        "INSERT INTO evaluation_consumed(decision_id, account_id, decision_ts_ms, evaluated_at_ms, quadrant)"
        " VALUES (?,?,?,?, 'nr')",
        (ulid(now + 2), rt.account_id, now, now),
    )
    await rt.db.execute(
        "INSERT INTO evaluation_state(account_id, updated_at_ms) VALUES (?,?)",
        (rt.account_id, now),
    )
    await rt.db.execute(
        "INSERT INTO kv(k,v) VALUES (?,?)", (f"eval_gate:{rt.account_id}", "0.5")
    )
    await rt.db.execute(
        "UPDATE accounts SET status='deleting', deleted_at_ms=? WHERE id=?",
        (now - 31 * 86400 * 1000, rt.account_id),
    )
    assert await rt.memory.purge_expired_accounts(now) == 1
    for table in ("policy_decisions", "evaluation_runs", "evaluation_consumed", "evaluation_state"):
        row = await rt.db.fetchone(f"SELECT COUNT(*) AS c FROM {table}")
        assert row["c"] == 0
    row = await rt.db.fetchone("SELECT COUNT(*) AS c FROM kv")
    assert row["c"] == 0


async def test_dev_endpoints_are_removed(tmp_path):
    rt = Runtime(settings(tmp_path))
    app = create_app(rt)
    paths = {route.path for route in app.routes}
    assert not any(path.startswith("/api/v1/dev") for path in paths)


async def test_user_session_can_delete_memory(tmp_path):
    rt = await make_runtime(tmp_path)
    await rt.db.execute(
        "INSERT INTO accounts(id, created_at_ms, status, tz, hmac_key) VALUES (?,?,'active',?,?)",
        ("acc_other", now_ms(), "Asia/Shanghai", b"other-key"),
    )
    memory_id = await rt.memory.add(rt.account_id, "周五要交周报")
    user_token = "user-session-token"
    await rt.db.execute(
        "INSERT INTO user_sessions(id, account_id, token_hash, created_at_ms, expires_at_ms, source)"
        " VALUES (?,?,?,?,?,'test')",
        (ulid(), rt.account_id, hash_secret(user_token), now_ms(), now_ms() + 3600_000),
    )
    await rt.db.execute(
        "INSERT INTO device_credentials(device_id, account_id, credential_hash, issued_at_ms)"
        " VALUES (?,?,?,?)",
        ("dev_api", rt.account_id, hash_secret("device-token"), now_ms()),
    )

    client = TestClient(create_app(rt))
    headers = {"Authorization": f"Bearer {user_token}"}
    listed = client.get("/api/v1/memory", headers=headers)
    assert listed.status_code == 200
    assert listed.json()["memories"][0]["id"] == memory_id
    assert client.delete(f"/api/v1/memory/{memory_id}", headers=headers).status_code == 200

    device_headers = {"Authorization": "Bearer device-token"}
    assert client.delete(f"/api/v1/memory/{memory_id}", headers=device_headers).status_code == 403
    assert client.get("/api/v1/memory", headers=device_headers).status_code == 200

    commitment_id = await rt.commitments.create(rt.account_id, "交周报")
    assert client.post(f"/api/v1/commitments/{commitment_id}/complete",
                       headers=device_headers).status_code == 403
    assert client.post(f"/api/v1/commitments/{commitment_id}/complete",
                       headers=headers).status_code == 200
    saved = await rt.db.fetchone("SELECT status FROM commitments WHERE id=?", (commitment_id,))
    assert saved["status"] == "done"

    created_draft = await rt.policy.create_act_draft(
        rt.account_id, "dev_api", "commitment.create",
        {"content": "确认草稿测试", "due_at_ms": None}, "提醒：确认草稿测试",
    )
    draft = {"action": "commitment.create", "payload": {}, "intent_id": created_draft["id"]}
    assert client.post("/api/v1/drafts/confirm", headers=device_headers, json=draft).status_code == 403
    confirmed = client.post("/api/v1/drafts/confirm", headers=headers, json=draft)
    assert confirmed.status_code == 200
    created = await rt.db.fetchone(
        "SELECT * FROM commitments WHERE content='确认草稿测试' AND status='open'"
    )
    assert created is not None
    assert confirmed.json()["commitment_id"] == created["id"]
    memories = await rt.db.fetchall(
        "SELECT * FROM memories WHERE kind='commitment' AND commitment_id=?", (created["id"],)
    )
    assert len(memories) == 1


async def test_draft_inbox_confirm_cancel_and_lifecycle(tmp_path):
    from mind.app.learning import Learning

    rt = await make_runtime(tmp_path)
    user_token = "draft-user-token"
    await rt.db.execute(
        "INSERT INTO user_sessions(id, account_id, token_hash, created_at_ms, expires_at_ms, source)"
        " VALUES (?,?,?,?,?,'test')",
        (ulid(), rt.account_id, hash_secret(user_token), now_ms(), now_ms() + 3600_000),
    )
    await rt.db.execute(
        "INSERT INTO device_credentials(device_id, account_id, credential_hash, issued_at_ms)"
        " VALUES (?,?,?,?)",
        ("dev_draft", rt.account_id, hash_secret("draft-device-token"), now_ms()),
    )
    first = await rt.policy.create_act_draft(
        rt.account_id, "dev_draft", "commitment.create",
        {"content": "草稿A", "due_at_ms": None}, "提醒：草稿A",
    )
    second = await rt.policy.create_act_draft(
        rt.account_id, "dev_draft", "todo.create",
        {"content": "草稿B", "due_at_ms": None}, "待办：草稿B",
    )
    third = await rt.policy.create_act_draft(
        rt.account_id, "dev_draft", "commitment.create",
        {"content": "草稿C", "due_at_ms": None}, "提醒：草稿C",
    )

    client = TestClient(create_app(rt))
    user = {"Authorization": f"Bearer {user_token}"}
    device = {"Authorization": "Bearer draft-device-token"}
    listed = client.get("/api/v1/drafts", headers=user).json()["drafts"]
    assert {item["id"] for item in listed} == {first["id"], second["id"], third["id"]}

    confirm = {"action": "commitment.create", "payload": {}, "intent_id": first["id"]}
    assert client.post("/api/v1/drafts/confirm", headers=device, json=confirm).status_code == 403
    wrong = {"action": "todo.create", "payload": {}, "intent_id": first["id"]}
    assert client.post("/api/v1/drafts/confirm", headers=user, json=wrong).status_code == 400
    ok = client.post("/api/v1/drafts/confirm", headers=user, json=confirm)
    assert ok.status_code == 200
    saved = await rt.db.fetchone("SELECT status FROM intents WHERE id=?", (first["id"],))
    assert saved["status"] == "acked"
    commitment = await rt.db.fetchone(
        "SELECT * FROM commitments WHERE content='草稿A' AND status='open'"
    )
    assert commitment is not None
    assert client.post("/api/v1/drafts/confirm", headers=user, json=confirm).status_code == 404

    assert client.post(f"/api/v1/drafts/{second['id']}/cancel", headers=user).status_code == 200
    saved = await rt.db.fetchone("SELECT status FROM intents WHERE id=?", (second["id"],))
    assert saved["status"] == "cancelled"

    await Learning(rt.db).consume(rt.account_id, third["id"], 3)
    saved = await rt.db.fetchone("SELECT status FROM intents WHERE id=?", (third["id"],))
    assert saved["status"] == "pending"


async def test_ui_draft_confirm_returns_execute_payload(tmp_path):
    rt = await make_runtime(tmp_path)
    user_token = "ui-user-token"
    await rt.db.execute(
        "INSERT INTO user_sessions(id, account_id, token_hash, created_at_ms, expires_at_ms, source)"
        " VALUES (?,?,?,?,?,'test')",
        (ulid(), rt.account_id, hash_secret(user_token), now_ms(), now_ms() + 3600_000),
    )
    await rt.db.execute(
        "INSERT INTO device_credentials(device_id, account_id, credential_hash, issued_at_ms)"
        " VALUES (?,?,?,?)",
        ("dev_ui", rt.account_id, hash_secret("ui-device-token"), now_ms()),
    )
    draft = await rt.policy.create_act_draft(
        rt.account_id, "dev_ui", "ui.open_app",
        {"package": "com.android.settings"}, "打开应用：com.android.settings",
    )
    client = TestClient(create_app(rt))
    user = {"Authorization": f"Bearer {user_token}"}

    invalid = client.post(
        "/api/v1/drafts/confirm",
        headers=user,
        json={"action": "ui.open_app", "payload": {"package": "not a package"}},
    )
    assert invalid.status_code == 400

    confirmed = client.post(
        "/api/v1/drafts/confirm",
        headers=user,
        json={"action": "ui.open_app", "payload": {}, "intent_id": draft["id"]},
    )
    assert confirmed.status_code == 200
    body = confirmed.json()
    assert body["execute"] == {
        "action": "ui.open_app",
        "payload": {"package": "com.android.settings"},
    }
    saved = await rt.db.fetchone("SELECT status FROM intents WHERE id=?", (draft["id"],))
    assert saved["status"] == "acked"
    commitments = await rt.db.fetchall("SELECT * FROM commitments WHERE account_id=?", (rt.account_id,))
    assert commitments == []

    auto_draft = await rt.policy.create_act_draft(
        rt.account_id, "dev_ui", "ui.tap_text", {"text": "确定"}, "点击「确定」",
    )
    auto = client.post(
        "/api/v1/drafts/confirm",
        headers=user,
        json={"action": "ui.tap_text", "payload": {}, "intent_id": auto_draft["id"], "auto": True},
    )
    assert auto.status_code == 200
    audit_row = await rt.db.fetchone(
        "SELECT action FROM audit_log WHERE action='draft.auto_confirm'"
    )
    assert audit_row is not None

    reminder = await rt.policy.create_act_draft(
        rt.account_id, "dev_ui", "commitment.create",
        {"content": "自动确认不应落到承诺", "due_at_ms": None}, "提醒：x",
    )
    rejected = client.post(
        "/api/v1/drafts/confirm",
        headers=user,
        json={"action": "commitment.create", "payload": {}, "intent_id": reminder["id"], "auto": True},
    )
    assert rejected.status_code == 400


async def test_act_draft_stays_pending_after_dispatch(tmp_path):
    """草稿推送到通知后必须仍是 pending，否则收件箱和确认入口都会失效。"""
    rt = await make_runtime(tmp_path)
    device_id = "dev_draft_send"
    await rt.db.execute(
        "INSERT INTO device_credentials(device_id, account_id, credential_hash, issued_at_ms)"
        " VALUES (?,?,?,?)",
        (device_id, rt.account_id, hash_secret("draft-send-token"), now_ms()),
    )
    await rt.db.execute(
        "INSERT INTO presence(device_id, account_id, state, updated_at_ms) VALUES (?,?,'online',?)",
        (device_id, rt.account_id, now_ms()),
    )
    draft = await rt.policy.create_act_draft(
        rt.account_id, device_id, "commitment.create",
        {"content": "投递后仍可确认", "due_at_ms": None}, "提醒：投递后仍可确认",
    )

    assert await rt.outbox.tick() == 1
    assert [message.intent.action for _, _, message in rt.bus.published] == ["commitment.create"]
    saved = await rt.db.fetchone("SELECT status, retry_count FROM intents WHERE id=?", (draft["id"],))
    assert saved["status"] == "pending"
    assert saved["retry_count"] == 1
    # 已经推送过的草稿不应每个 tick 重复推送
    assert await rt.outbox.tick() == 0

    client = TestClient(create_app(rt))
    headers = {"Authorization": f"Bearer {rt.settings.dev_token}"}
    listed = client.get("/api/v1/drafts", headers=headers).json()["drafts"]
    assert [item["id"] for item in listed] == [draft["id"]]
    confirmed = client.post(
        "/api/v1/drafts/confirm",
        headers=headers,
        json={"action": "commitment.create", "payload": {}, "intent_id": draft["id"]},
    )
    assert confirmed.status_code == 200
    saved = await rt.db.fetchone("SELECT status FROM intents WHERE id=?", (draft["id"],))
    assert saved["status"] == "acked"


async def test_situations_and_policies_are_account_scoped(tmp_path):
    rt = await make_runtime(tmp_path)
    other = "acc_other"
    await rt.db.execute(
        "INSERT INTO accounts(id, created_at_ms, status, tz, hmac_key) VALUES (?,?,'active',?,?)",
        (other, now_ms(), "Asia/Shanghai", b"other-key"),
    )
    await rt.situations.ensure_default(rt.account_id, rt.features.version)
    await rt.situations.ensure_default(other, rt.features.version)

    rows = await rt.db.fetchall(
        "SELECT account_id FROM situations WHERE id='sit_default' ORDER BY account_id"
    )
    assert {row["account_id"] for row in rows} == {other, rt.account_id}

    await rt.db.execute(
        "UPDATE policies SET weight=0.9 WHERE account_id=? AND situation_id='sit_default'", (other,)
    )
    first = await rt.db.fetchone(
        "SELECT weight FROM policies WHERE account_id=? AND situation_id='sit_default'", (rt.account_id,)
    )
    assert first["weight"] != 0.9

    await rt.situations.rename(other, "sit_default", "他人的默认")
    first = await rt.db.fetchone(
        "SELECT label FROM situations WHERE account_id=? AND id='sit_default'", (rt.account_id,)
    )
    second = await rt.db.fetchone(
        "SELECT label FROM situations WHERE account_id=? AND id='sit_default'", (other,)
    )
    assert second["label"] == "他人的默认"
    assert first["label"] != "他人的默认"


async def _add_routing_device(rt: Runtime, device_id: str, form_factor: str,
                              caps: tuple[str, ...], presence: str = "online",
                              last_seen_ms: int | None = None) -> None:
    await rt.db.execute(
        "INSERT OR REPLACE INTO device_credentials(device_id, account_id, credential_hash, issued_at_ms)"
        " VALUES (?,?,?,?)",
        (device_id, rt.account_id, hash_secret(f"cred:{device_id}"), now_ms()),
    )
    await rt.db.execute(
        "INSERT INTO devices(id, account_id, form_factor, fw, last_seen_ms, clock_confident, created_at_ms)"
        " VALUES (?,?,?,?,?,1,?)",
        (device_id, rt.account_id, form_factor, "test", last_seen_ms or now_ms(), now_ms()),
    )
    for cap in caps:
        await rt.db.execute(
            "INSERT INTO capabilities(device_id, capability) VALUES (?,?)", (device_id, cap)
        )
    if presence:
        await rt.db.execute(
            "INSERT INTO presence(device_id, account_id, state, updated_at_ms) VALUES (?,?,?,?)",
            (device_id, rt.account_id, presence, now_ms()),
        )


async def test_routing_prefers_capable_device(tmp_path):
    rt = await make_runtime(tmp_path)
    await _add_routing_device(rt, "dev_phone", "phone", ("notification", "usage.app"))
    await _add_routing_device(rt, "dev_wear", "wearable", ("notification",))
    assert await rt.routing.pick(rt.account_id, "sit_default", {"usage.app"}) == "dev_phone"
    assert await rt.routing.pick(rt.account_id, "sit_default", {"speech.tts"}) is None


async def test_routing_tie_breaks_to_lower_intrusion(tmp_path):
    rt = await make_runtime(tmp_path)
    await _add_routing_device(rt, "dev_phone", "phone", ("notification",))
    await _add_routing_device(rt, "dev_wear", "wearable", ("notification",))
    assert await rt.routing.pick(rt.account_id, "sit_default") == "dev_wear"


async def test_routing_skips_stale_devices(tmp_path):
    rt = await make_runtime(tmp_path)
    await _add_routing_device(rt, "dev_old", "phone", ("notification",), presence="offline",
                              last_seen_ms=now_ms() - 60 * 60 * 1000)
    assert await rt.routing.pick(rt.account_id, "sit_default") is None


async def test_consolidate_llm_summarize_reads_content_via_http(tmp_path, monkeypatch):
    import httpx
    from mind.app.embeddings import local_embed, pack

    rt = await make_runtime(tmp_path)
    object.__setattr__(rt.settings, "llm_base_url", "http://127.0.0.1:9999/v1")
    object.__setattr__(rt.settings, "llm_model", "test-model")
    object.__setattr__(rt.settings, "llm_memory_summarize", True)
    rt.memory.settings = rt.settings

    captured_prompts: list[str] = []

    class FakeResp:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "choices": [{
                    "message": {
                        "content": '{"kind":"fact","importance":0.8,"confidence":0.9,"content":"用户近期每天早上喝美式咖啡"}'
                    }
                }]
            }

    async def fake_post(self, url, **kwargs):
        captured_prompts.append(kwargs["json"]["messages"][1]["content"])
        return FakeResp()

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    vec = pack(local_embed("早上喝美式咖啡提神"))
    now = now_ms()
    for idx, text in enumerate(("早上喝美式咖啡", "早上习惯喝美式咖啡", "早晨来一杯美式咖啡")):
        await rt.db.execute(
            "INSERT INTO memories(id, account_id, kind, content, embedding, layer, importance,"
            " stability_days, last_access_ms, access_count, created_at_ms, valid_from_ms, confidence, evidence_count)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ulid(), rt.account_id, "fact", text, vec, "short", 0.5, 2.0, now, 0, now - idx * 1000, now, 0.8, 1),
        )
    summary_result = await rt.memory.consolidate(rt.account_id, at_ms=now)
    assert summary_result["summarized"] == 3
    assert len(captured_prompts) == 1
    assert "美式咖啡" in captured_prompts[0]


async def test_purge_and_account_purge_clean_links_and_summaries(tmp_path):
    rt = await make_runtime(tmp_path)
    m1 = await rt.memory.add(rt.account_id, "喜欢喝拿铁咖啡", layer="long")
    m2 = await rt.memory.add(rt.account_id, "每天早上喝拿铁咖啡", layer="long")
    await rt.db.execute(
        "INSERT OR IGNORE INTO memory_links(src_id, dst_id, weight, created_at_ms) VALUES (?,?,?,?)",
        (m1, m2, 0.9, now_ms()),
    )
    await rt.memory.delete(rt.account_id, m1)
    await rt.memory.purge(before_ms=now_ms() + 1000)
    links = await rt.db.fetchall("SELECT * FROM memory_links WHERE src_id=? OR dst_id=?", (m1, m1))
    assert links == []

    conv_id = await rt.dialogue._conversation(rt.account_id)
    await rt.db.execute(
        "INSERT INTO conversation_summaries(conversation_id, account_id, summary, through_ms, updated_at_ms)"
        " VALUES (?,?,?,?,?)",
        (conv_id, rt.account_id, "摘要内容", now_ms(), now_ms()),
    )
    await rt.db.execute("INSERT OR REPLACE INTO kv(k,v) VALUES (?,?)", (f"drift_far:{rt.account_id}", "2"))
    await rt.memory.soft_delete_account(rt.account_id)
    future = now_ms() + 31 * 86400 * 1000
    assert await rt.memory.purge_expired_accounts(future) == 1
    assert await rt.db.fetchall("SELECT * FROM conversation_summaries WHERE account_id=?", (rt.account_id,)) == []
    assert await rt.db.fetchall("SELECT * FROM memory_links") == []
    assert await rt.db.fetchone("SELECT * FROM kv WHERE k=?", (f"drift_far:{rt.account_id}",)) is None


def test_decompress_gzip_limited_blocks_bombs():
    import gzip
    import pytest
    from mind.app.bus import MAX_COMPRESSED_BYTES, MAX_DECOMPRESSED_BYTES, decompress_gzip_limited

    normal = gzip.compress(b"hello" * 100)
    assert decompress_gzip_limited(normal) == b"hello" * 100

    with pytest.raises(ValueError, match="compressed_too_large"):
        decompress_gzip_limited(b"x" * (MAX_COMPRESSED_BYTES + 1))

    bomb = gzip.compress(b"\x00" * (MAX_DECOMPRESSED_BYTES + 1024))
    with pytest.raises(ValueError, match="decompressed_too_large"):
        decompress_gzip_limited(bomb)

    high_ratio = gzip.compress(b"a" * (MAX_COMPRESSED_BYTES + 5000))
    with pytest.raises(ValueError, match="compression_ratio_exceeded"):
        decompress_gzip_limited(high_ratio)


async def test_ingest_rejects_uncredentialed_and_inactive_and_preserves_dedupe(tmp_path):
    rt = await make_runtime(tmp_path)
    unauth_msg_id = ulid()
    await rt.ingest.handle(
        rt.account_id, "dev_unauth",
        upstream(rt.account_id, "dev_unauth", "manifest", manifest_body(), unauth_msg_id),
    )
    assert rt.bus.acks()[-1].result == envelope_pb2.Ack.REJECTED
    assert rt.bus.acks()[-1].reason == "unauthorized_device"

    await register_device(rt, "dev_auth")
    bad_msg_id = ulid()
    bad_event = envelope_pb2.Event(event_id=ulid(), ts_ms=now_ms(), type="INVALID_TYPE", confidence=0.9)
    await rt.ingest.handle(
        rt.account_id, "dev_auth",
        upstream(rt.account_id, "dev_auth", "events", envelope_pb2.EventBatch(events=[bad_event]), bad_msg_id),
    )
    assert rt.bus.acks()[-1].result == envelope_pb2.Ack.REJECTED
    assert await rt.db.fetchone("SELECT 1 FROM dedupe WHERE msg_id=?", (bad_msg_id,)) is None

    await rt.memory.soft_delete_account(rt.account_id)
    await rt.ingest.handle(
        rt.account_id, "dev_auth",
        upstream(rt.account_id, "dev_auth", "events",
                 envelope_pb2.EventBatch(events=[event("usage.app", {"pkg": "a"})])),
    )
    assert rt.bus.acks()[-1].result == envelope_pb2.Ack.REJECTED
    assert rt.bus.acks()[-1].reason == "account_inactive"


async def test_dev_token_empty_file_and_inactive_account_blocked(tmp_path, monkeypatch):
    from mind.app.config import _load_dev_token

    token_file = tmp_path / "dev_token"
    token_file.write_text("   \n", encoding="utf-8")
    monkeypatch.delenv("MIND_DEV_TOKEN", raising=False)
    monkeypatch.setenv("MIND_DEV_TOKEN_FILE", str(token_file))
    token, _ = _load_dev_token(tmp_path, rotate=False)
    assert len(token) >= 20

    rt = await make_runtime(tmp_path)
    await rt.memory.soft_delete_account(rt.account_id)
    client = TestClient(create_app(rt))
    res = client.get("/api/v1/status", headers={"Authorization": f"Bearer {rt.settings.dev_token}"})
    assert res.status_code == 403


async def test_confirm_draft_requires_intent_id_and_onboarding_requires_user(tmp_path):
    rt = await make_runtime(tmp_path)
    await rt.db.execute(
        "INSERT INTO device_credentials(device_id, account_id, credential_hash, issued_at_ms)"
        " VALUES (?,?,?,?)",
        ("dev_api2", rt.account_id, hash_secret("dev-tok-2"), now_ms()),
    )
    client = TestClient(create_app(rt))
    user_headers = {"Authorization": f"Bearer {rt.settings.dev_token}"}
    dev_headers = {"Authorization": "Bearer dev-tok-2"}

    missing = client.post(
        "/api/v1/drafts/confirm",
        headers=user_headers,
        json={"action": "commitment.create", "payload": {"content": "bypass"}},
    )
    assert missing.status_code == 400
    assert client.post("/api/v1/onboarding", headers=dev_headers, json={"answers": {"name": "x"}}).status_code == 403


async def test_pairing_anti_hijack_expired_poll_and_code_confirm(tmp_path):
    rt = await make_runtime(tmp_path)
    session = await pairing.create_session(rt.db, rt.account_id)
    first_claim = await pairing.claim(rt.db, session.token, "dev_1", "phone", "1.0")
    assert first_claim is not None
    # 已被认领的会话不可被再次认领劫持
    assert await pairing.claim(rt.db, session.token, "dev_evil", "phone", "1.0") is None
    # 支持 6 位数字配对码确认
    assert await pairing.confirm(rt.db, session.code, rt.account_id)
    # 过期会话 poll 返回 expired
    await rt.db.execute("UPDATE pairing_sessions SET expires_at_ms=? WHERE id=?", (now_ms() - 1000, session.id))
    assert await pairing.poll(rt.db, first_claim["poll_token"], "10.0.2.2", 1883) == {"status": "expired"}


async def test_backfill_links_isolated_by_account(tmp_path):
    from mind.app.embeddings import local_embed, pack

    rt = await make_runtime(tmp_path)
    other = "acc_other_mem"
    await rt.db.execute(
        "INSERT INTO accounts(id, created_at_ms, status, tz, hmac_key) VALUES (?,?,'active',?,?)",
        (other, now_ms(), "Asia/Shanghai", b"k"),
    )
    vec = pack(local_embed("相同主题的记忆内容"))
    now = now_ms()
    await rt.db.execute(
        "INSERT INTO memories(id, account_id, kind, content, embedding, layer, importance,"
        " stability_days, last_access_ms, access_count, created_at_ms, valid_from_ms, confidence, evidence_count)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("mem_a1", rt.account_id, "fact", "相同主题A", vec, "long", 0.5, 90.0, now, 0, now, now, 0.8, 1),
    )
    await rt.db.execute(
        "INSERT INTO memories(id, account_id, kind, content, embedding, layer, importance,"
        " stability_days, last_access_ms, access_count, created_at_ms, valid_from_ms, confidence, evidence_count)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("mem_b1", other, "fact", "相同主题B", vec, "long", 0.5, 90.0, now, 0, now, now, 0.8, 1),
    )
    assert await rt.memory.backfill_links() == 0
    assert await rt.db.fetchall("SELECT * FROM memory_links") == []


async def test_llm_reply_omits_ts_ms(tmp_path, monkeypatch):
    import httpx

    rt = await make_runtime(tmp_path)
    object.__setattr__(rt.settings, "llm_base_url", "http://127.0.0.1:9999/v1")
    object.__setattr__(rt.settings, "llm_model", "test-model")
    sent_messages: list[dict] = []

    class FakeResp:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {"choices": [{"message": {"content": "收到"}}]}

    async def fake_post(self, url, **kwargs):
        sent_messages.extend(kwargs["json"]["messages"])
        return FakeResp()

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    await rt.dialogue.reply(rt.account_id, "你好")
    assert len(sent_messages) >= 2
    assert all("ts_ms" not in msg for msg in sent_messages)


async def test_policy_speech_tts_dedupe_and_learning_cap(tmp_path):
    from mind.app.learning import MAX_SIGNAL_WEIGHT

    rt = await make_runtime(tmp_path)
    await _add_routing_device(rt, "dev_tts", "phone", ("notification", "speech.tts"))
    await rt.db.execute(
        "UPDATE policies SET channel_prior=? WHERE account_id=? AND situation_id='sit_default'",
        ('{"speech": 10.0, "notification": 0.1}', rt.account_id),
    )
    state = {"id": ulid(), "availability": "open", "evidence": []}
    i1 = await rt.policy.create_intent(rt.account_id, "dev_tts", "sit_default", state, at=1_700_000_000_000)
    i2 = await rt.policy.create_intent(rt.account_id, "dev_tts", "sit_default", state,
                                       at=1_700_000_000_000 + 31 * 60 * 1000, skip_dedupe=True)
    assert i1["kind"] == "SPEAK"
    row1 = await rt.db.fetchone("SELECT dedupe_key FROM intents WHERE id=?", (i1["id"],))
    row2 = await rt.db.fetchone("SELECT dedupe_key FROM intents WHERE id=?", (i2["id"],))
    assert row1["dedupe_key"] != row2["dedupe_key"]

    await rt.db.execute(
        "INSERT INTO signal_weights(id, account_id, signal_id, signature_json, weight, sample_count,"
        " neg_streak, status, updated_at_ms) VALUES (?,?,?,?,?,?,?,?,?)",
        (ulid(), rt.account_id, "sig_cap_test", '["usage.app"]', 0.19, 10, 0, "active", now_ms()),
    )
    await rt.learning._update_signal(rt.account_id, "sig_cap_test", 1.0)
    updated = await rt.db.fetchone(
        "SELECT weight FROM signal_weights WHERE account_id=? AND signal_id='sig_cap_test'",
        (rt.account_id,),
    )
    assert updated["weight"] <= MAX_SIGNAL_WEIGHT


async def test_concurrent_audit_log_hash_chain(tmp_path):
    import asyncio
    from mind.app.audit import log as audit_log

    rt = await make_runtime(tmp_path)
    await asyncio.gather(*(
        audit_log(rt.db, rt.account_id, "system", f"test.action.{i}", "test", str(i))
        for i in range(10)
    ))
    rows = await rt.db.fetchall(
        "SELECT prev_hash, hash FROM audit_log WHERE account_id=? ORDER BY rowid ASC",
        (rt.account_id,),
    )
    assert len(rows) == 10
    for idx in range(1, len(rows)):
        assert rows[idx]["prev_hash"] == rows[idx - 1]["hash"]


async def test_websocket_chat_auth_and_reply(tmp_path):
    import pytest
    from starlette.websockets import WebSocketDisconnect

    rt = await make_runtime(tmp_path)
    client = TestClient(create_app(rt))
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/api/v1/chat/ws?token=bad-token"):
            pass

    with client.websocket_connect(f"/api/v1/chat/ws?token={rt.settings.dev_token}") as ws:
        ws.send_json({"text": "你好"})
        reply = ws.receive_json()
        assert reply["type"] == "reply"
        assert reply["reply"]


async def test_metrics_and_situation_merge_delete(tmp_path):
    rt = await make_runtime(tmp_path)
    await rt.dialogue.reply(rt.account_id, "你怎么知道我累了")
    await rt.db.execute(
        "INSERT INTO situations(id, account_id, centroid_json, label, weight, sample_count, first_seen_ms)"
        " VALUES (?,?,?,?,?,?,?)",
        ("sit_custom", rt.account_id, '{"usage": 0.5}', "工作", 0.6, 5, now_ms()),
    )
    client = TestClient(create_app(rt))
    headers = {"Authorization": f"Bearer {rt.settings.dev_token}"}

    m = client.get("/api/v1/metrics", headers=headers).json()
    assert "reply_rate" in m and "disturb_rate" in m
    assert m["magic_moments_7d"] >= 1

    assert client.delete("/api/v1/situations/sit_default", headers=headers).status_code == 400
    assert client.delete("/api/v1/situations/sit_custom", headers=headers).status_code == 200
    assert await rt.db.fetchone("SELECT 1 FROM situations WHERE id='sit_custom'") is None


async def test_discovery_retired_and_string_availability_and_unsent_eval(tmp_path):
    rt = await make_runtime(tmp_path)
    await register_device(rt, "dev_disc")
    now = now_ms()
    train_ts = now - 5 * 86400 * 1000
    holdout_ts = now - 86400 * 1000

    # 1. retired 信号不能被 discovery 重新激活
    sig_id = discovery._signal_id(rt.account_id, ["usage.app"])
    await rt.db.execute(
        "INSERT INTO signal_weights(id, account_id, signal_id, signature_json, weight, sample_count,"
        " neg_streak, status, updated_at_ms) VALUES (?,?,?,?,?,?,?,?,?)",
        (ulid(), rt.account_id, sig_id, '["usage.app"]', 0.0, 10, 5, "retired", now),
    )
    await rt.db.execute(
        "INSERT INTO event_catalog(account_id, type, first_seen_ms, last_seen_ms, count, stats_json)"
        " VALUES (?,?,?,?,?,?)",
        (rt.account_id, "usage.app", train_ts, now, 30, "{}"),
    )
    for idx in range(22):
        ts = train_ts + idx * 3600_000 if idx < 14 else holdout_ts + (idx - 14) * 3600_000
        await rt.db.execute(
            "INSERT INTO events(id, account_id, device_id, ts_ms, duration_ms, type, attrs_json,"
            " confidence, local_ctx, path, ingested_at_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (ulid(ts), rt.account_id, "dev_disc", ts - 10_000, 0, "usage.app", "{}", 1.0, "", "realtime", ts),
        )
        intent_id = ulid(ts)
        await rt.db.execute(
            "INSERT INTO intents(id, account_id, situation_id, device_id, kind, text, tone, channel,"
            " priority, expires_at_ms, dedupe_key, evidence_json, status, created_at_ms, scheduled_at_ms)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (intent_id, rt.account_id, "sit_default", "dev_disc", "NOTIFY", "hi", "gentle",
             "notification", 5, ts + 60_000, f"k:{idx}", "[]", "acked", ts, ts),
        )
        await rt.db.execute(
            "INSERT INTO feedback(id, account_id, intent_id, device_id, reaction, latency_ms, note, ts_ms)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (ulid(ts), rt.account_id, intent_id, "dev_disc", 2, 100, "", ts + 1000),
        )
    await discovery.run(rt.db, rt.account_id, rt.features, at_ms=now)
    retired_row = await rt.db.fetchone(
        "SELECT status FROM signal_weights WHERE account_id=? AND signal_id=?",
        (rt.account_id, sig_id),
    )
    assert retired_row["status"] == "retired"

    # 2. _mine_precursors 能处理字符串 availability 突变
    base_ts = now - 10 * 3600_000
    for i in range(18):
        ts = base_ts + i * 30 * 60_000
        avail = "open" if i < 14 else "resting"
        await rt.db.execute(
            "INSERT INTO states(id, account_id, ts_ms, vector_json, evidence_json, feature_version, confidence)"
            " VALUES (?,?,?,?,?,?,?)",
            (ulid(ts), rt.account_id, ts, json.dumps({"availability": avail, "energy": 0.8}), "[]", "v1", 0.9),
        )
    precursor_events = [
        ("sys.battery_low", base_ts + 14 * 30 * 60_000 - 60_000),
        ("sys.battery_low", base_ts + 15 * 30 * 60_000 - 60_000),
    ]
    precursors = await discovery._mine_precursors(
        rt.db, rt.account_id, base_ts, now, discovery._EventIndex(precursor_events)
    )
    assert isinstance(precursors, list)

    # 3. sent_at_ms 为 None 的过期意图即使期间有 sys.screen on=true 也必须判 unseen（False）
    unsent_id = ulid()
    await rt.db.execute(
        "INSERT INTO events(id, account_id, device_id, ts_ms, duration_ms, type, attrs_json,"
        " confidence, local_ctx, path, ingested_at_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (ulid(), rt.account_id, "dev_disc", now - 30_000, 0, "sys.screen", '{"on":"true"}',
         1.0, "", "realtime", now - 30_000),
    )
    assert await rt.evaluation._has_delivery_evidence({
        "account_id": rt.account_id,
        "sent_at_ms": None,
        "created_at_ms": now - 60_000,
        "expires_at_ms": now,
    }) is False
