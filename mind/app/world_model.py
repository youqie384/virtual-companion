from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from .config import Settings
from .db import Database
from .features import (
    FeatureRegistry,
    HEURISTIC_RANGES,
    Window,
    EventView,
    load_stats,
    update_stats,
    zscore,
)
from .ids import now_ms, ulid

SAMPLE_INTERVAL_MS = 5 * 60 * 1000


def _clamp(value: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, value))


def _weighted(parts: list[tuple[float, float]], default: float) -> float:
    total = sum(weight for _, weight in parts)
    if total <= 0:
        return default
    return sum(value * weight for value, weight in parts) / total


class WorldModel:
    def __init__(self, db: Database, registry: FeatureRegistry | object, settings: Settings):
        self.db = db
        self._registry = registry
        self.settings = settings

    def _for_account(self, account_id: str) -> FeatureRegistry:
        if callable(self._registry):
            return self._registry(account_id)
        return self._registry

    async def _window(self, account_id: str, at_ms: int) -> Window:
        account = await self.db.fetchone("SELECT tz FROM accounts WHERE id=?", (account_id,))
        tz = ZoneInfo(account["tz"] if account else self.settings.tz)
        rows = await self.db.fetchall(
            "SELECT id, ts_ms, type, attrs_json, confidence, duration_ms FROM events"
            " WHERE account_id=? AND deleted_at_ms IS NULL AND ts_ms >= ? AND ts_ms <= ?"
            " ORDER BY ts_ms ASC LIMIT 4000",
            (account_id, at_ms - 30 * 60 * 1000, at_ms + 60 * 1000),
        )
        events = []
        for row in rows:
            try:
                attrs = json.loads(row["attrs_json"])
            except json.JSONDecodeError:
                attrs = {}
            events.append(
                EventView(row["id"], row["ts_ms"], row["type"], attrs, row["confidence"], row["duration_ms"])
            )
        return Window(events=events, now_ms=at_ms, tz=tz)

    async def latest_state(self, account_id: str) -> dict | None:
        row = await self.db.fetchone(
            "SELECT * FROM states WHERE account_id=? ORDER BY ts_ms DESC LIMIT 1", (account_id,)
        )
        if not row:
            return None
        payload = json.loads(row["vector_json"])
        payload.update({"id": row["id"], "ts_ms": row["ts_ms"], "feature_version": row["feature_version"]})
        return payload

    async def compute(self, account_id: str, at_ms: int | None = None, force: bool = False) -> dict | None:
        at = at_ms or now_ms()
        last = await self.db.fetchone(
            "SELECT id, ts_ms FROM states WHERE account_id=? ORDER BY ts_ms DESC LIMIT 1", (account_id,)
        )
        if last and not force and at - last["ts_ms"] < SAMPLE_INTERVAL_MS:
            return await self.latest_state(account_id)

        window = await self._window(account_id, at)
        if not window.events and last:
            return await self.latest_state(account_id)
        registry = self._for_account(account_id)
        values, evidence_map, signals_used = registry.extract(window)
        stats = await load_stats(self.db, account_id)
        z_values = {fid: zscore(fid, value, stats.get(fid)) for fid, value in values.items()}

        hour = window.local_hour()
        night = 1.0 if (hour < 6 or hour >= 23) else 0.0
        battery_norm = values.get("battery_pct", 60.0) / 100.0
        usage_load = _clamp(values.get("usage_fg_minutes", 0.0) / 30.0)
        notif_load = _clamp(values.get("notif_count", 0.0) / 20.0)
        switch_load = _clamp(values.get("usage_switches", 0.0) / 6.0)
        still_ratio = values.get("motion_still_ratio", 0.5)
        audio = values.get("audio_energy", 0.0)
        steps_activity = _clamp(values.get("steps", 0.0) / 1200.0)

        energy_parts: list[tuple[float, float]] = []
        if "battery_pct" in values:
            energy_parts.append((battery_norm, 0.5))
        energy_parts.append((1.0 - 0.8 * night, 0.2))
        energy_parts.append((_clamp(0.5 + 0.5 * steps_activity - 0.5 * usage_load), 0.3))
        energy = _clamp(_weighted(energy_parts, 0.55))

        cognitive_load = _clamp(
            _weighted(
                [
                    (switch_load, 0.4),
                    (notif_load, 0.35),
                    (usage_load, 0.25),
                ],
                0.5,
            )
        )
        social_battery = _clamp(
            _weighted(
                [
                    (1.0 - 0.7 * notif_load, 0.5),
                    (1.0 - 0.5 * usage_load, 0.3),
                    (still_ratio, 0.2),
                ],
                0.6,
            )
        )
        affect = _clamp(
            0.4
            + 0.2 * (still_ratio - 0.5)
            - 0.5 * notif_load
            + 0.15 * (audio - 0.3),
            -1.0,
            1.0,
        )
        arousal = _clamp(0.3 + 0.4 * (1.0 - still_ratio) + 0.3 * audio)

        if night:
            availability = "resting"
        elif energy < 0.3 or cognitive_load > 0.75 or affect < -0.25:
            availability = "cautious"
        else:
            availability = "open"

        evidence_ids: list[str] = []
        for ids in evidence_map.values():
            for event_id in ids:
                if event_id not in evidence_ids:
                    evidence_ids.append(event_id)
        confidence = _clamp(len(values) / max(len(registry.all()), 1))

        state_id = ulid(at)
        vector = {
            "ts_ms": at,
            "energy": round(energy, 3),
            "social_battery": round(social_battery, 3),
            "cognitive_load": round(cognitive_load, 3),
            "affect": round(affect, 3),
            "arousal": round(arousal, 3),
            "availability": availability,
            "confidence": round(confidence, 3),
            "evidence": evidence_ids[:12],
            "signals_used": signals_used,
            "raw": {k: round(v, 4) for k, v in values.items()},
            "z": {k: round(v, 4) for k, v in z_values.items()},
            "feature_version": registry.version,
        }
        await self.db.execute(
            "INSERT INTO states(id, account_id, ts_ms, vector_json, evidence_json, feature_version, confidence)"
            " VALUES (?,?,?,?,?,?,?)",
            (
                state_id,
                account_id,
                at,
                json.dumps(vector, ensure_ascii=False),
                json.dumps(evidence_ids[:12], ensure_ascii=False),
                registry.version,
                round(confidence, 3),
            ),
        )
        await update_stats(self.db, account_id, values, at)
        vector["id"] = state_id
        return vector

    def is_key_event(self, account_signals: list[dict], window: Window) -> bool:
        """关键事件：weight >= 0.15 的活跃信号被触发。"""
        fired = {signal["signal_id"] for signal in account_signals if signal.get("weight", 0) >= 0.15}
        if not fired:
            return False
        types = {e.type for e in window.events}
        for signal in account_signals:
            if signal["signal_id"] in fired and any(t in types for t in signal.get("signature", [])):
                return True
        return False
