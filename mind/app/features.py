from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol
from zoneinfo import ZoneInfo

from .db import Database
from .ids import now_ms

WINDOW_MS = 30 * 60 * 1000

# 冷启动阶段（样本 < 10）用固定量程归一化，避免假 z-score。
HEURISTIC_RANGES: dict[str, tuple[float, float]] = {
    "time_of_day": (0.0, 24.0),
    "battery_pct": (0.0, 100.0),
    "charging": (0.0, 1.0),
    "screen_on": (0.0, 1.0),
    "screen_ratio": (0.0, 1.0),
    "usage_switches": (0.0, 8.0),
    "usage_fg_minutes": (0.0, 30.0),
    "notif_count": (0.0, 30.0),
    "notif_high_ratio": (0.0, 1.0),
    "motion_still_ratio": (0.0, 1.0),
    "steps": (0.0, 600.0),
    "audio_energy": (0.0, 1.0),
    "light_lux": (0.0, 1000.0),
    "rhythm_chars_per_min": (0.0, 300.0),
}

FEATURE_WEIGHTS: dict[str, float] = {
    "time_of_day": 1.2,
}


@dataclass
class EventView:
    id: str
    ts_ms: int
    type: str
    attrs: dict[str, str]
    confidence: float
    duration_ms: int = 0


@dataclass
class Window:
    events: list[EventView]
    now_ms: int
    tz: ZoneInfo

    def of(self, *types: str) -> list[EventView]:
        wanted = set(types)
        return [e for e in self.events if e.type in wanted]

    def latest(self, *types: str) -> EventView | None:
        for event in reversed(self.events):
            if event.type in types:
                return event
        return None

    def local_hour(self, ts_ms: int | None = None) -> float:
        dt = datetime.fromtimestamp((ts_ms or self.now_ms) / 1000, tz=self.tz)
        return dt.hour + dt.minute / 60.0


@dataclass
class FeatureValue:
    feature_id: str
    value: float
    evidence: list[str] = field(default_factory=list)
    signal_id: str | None = None


class FeatureExtractor(Protocol):
    id: str
    version: str

    def extract(self, window: Window) -> FeatureValue | None: ...


def _float(attrs: dict[str, str], key: str) -> float | None:
    """脏数据返回 None（该特征本次缺失），不猜测、不兜底为零。"""
    raw = attrs.get(key)
    if raw is None or raw == "":
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    return value


class _Base:
    id = ""
    version = "1"

    def _result(self, value: float, evidence: list[str]) -> FeatureValue:
        return FeatureValue(self.id, value, evidence)


class TimeOfDay(_Base):
    id = "time_of_day"

    def extract(self, window: Window) -> FeatureValue:
        return self._result(window.local_hour(), [])


class BatteryPct(_Base):
    id = "battery_pct"

    def extract(self, window: Window) -> FeatureValue | None:
        event = window.latest("power.battery")
        if not event:
            return None
        value = _float(event.attrs, "pct")
        if value is None or not (0 <= value <= 100):
            return None
        return self._result(value, [event.id])


class Charging(_Base):
    id = "charging"

    def extract(self, window: Window) -> FeatureValue | None:
        event = window.latest("power.battery")
        if not event:
            return None
        raw = event.attrs.get("charging")
        if raw not in ("true", "false"):
            return None
        return self._result(1.0 if raw == "true" else 0.0, [event.id])


class ScreenOn(_Base):
    id = "screen_on"

    def extract(self, window: Window) -> FeatureValue | None:
        event = window.latest("sys.screen")
        if not event:
            return None
        raw = event.attrs.get("on")
        if raw not in ("true", "false"):
            return None
        return self._result(1.0 if raw == "true" else 0.0, [event.id])


class ScreenRatio(_Base):
    id = "screen_ratio"

    def extract(self, window: Window) -> FeatureValue | None:
        events = window.of("sys.screen")
        if not events:
            return None
        on = sum(1 for e in events if e.attrs.get("on") == "true")
        return self._result(on / len(events), [e.id for e in events[-5:]])


class UsageSwitches(_Base):
    id = "usage_switches"

    def extract(self, window: Window) -> FeatureValue | None:
        events = window.of("usage.app")
        if not events:
            return None
        packages = {e.attrs.get("pkg", "") for e in events if e.attrs.get("pkg")}
        return self._result(float(len(packages)), [e.id for e in events[-5:]])


class UsageFgMinutes(_Base):
    id = "usage_fg_minutes"

    def extract(self, window: Window) -> FeatureValue | None:
        events = window.of("usage.app")
        if not events:
            return None
        total = 0.0
        for event in events:
            fg = _float(event.attrs, "fg_ms")
            if fg is not None and fg >= 0:
                total += fg
        return self._result(min(total / 60000.0, 600.0), [e.id for e in events[-3:]])


class NotifCount(_Base):
    id = "notif_count"

    def extract(self, window: Window) -> FeatureValue | None:
        events = window.of("notif.meta")
        if not events:
            return None
        return self._result(float(len(events)), [e.id for e in events[-3:]])


class NotifHighRatio(_Base):
    id = "notif_high_ratio"

    def extract(self, window: Window) -> FeatureValue | None:
        events = window.of("notif.meta")
        if not events:
            return None
        high = sum(1 for e in events if e.attrs.get("priority") == "high")
        return self._result(high / len(events), [e.id for e in events[-3:]])


class MotionStillRatio(_Base):
    id = "motion_still_ratio"

    def extract(self, window: Window) -> FeatureValue | None:
        events = window.of("motion.activity")
        if not events:
            return None
        still = sum(1 for e in events if e.attrs.get("activity") == "still")
        return self._result(still / len(events), [e.id for e in events[-3:]])


class Steps(_Base):
    id = "steps"

    def extract(self, window: Window) -> FeatureValue | None:
        events = window.of("motion.step")
        values: list[float] = []
        for event in events:
            count = _float(event.attrs, "count")
            if count is not None and count >= 0:
                values.append(count)
        if not values:
            return None
        delta = max(values) - min(values)
        # count 可能是累计值；窗口内差值作为活动量
        return self._result(min(delta, 5000.0), [e.id for e in events[-3:]])


class AudioEnergy(_Base):
    id = "audio_energy"

    def extract(self, window: Window) -> FeatureValue | None:
        event = window.latest("audio.energy")
        if not event:
            return None
        db = _float(event.attrs, "db")
        if db is None or not (-100 <= db <= 0):
            return None
        return self._result(min(max(10 ** (db / 20.0), 0.0), 1.0), [event.id])


class LightLux(_Base):
    id = "light_lux"

    def extract(self, window: Window) -> FeatureValue | None:
        event = window.latest("env.light")
        if not event:
            return None
        lux = _float(event.attrs, "lux")
        if lux is None or lux < 0:
            return None
        return self._result(min(lux, 100000.0), [event.id])


class Rhythm(_Base):
    id = "rhythm_chars_per_min"

    def extract(self, window: Window) -> FeatureValue | None:
        event = window.latest("input.rhythm")
        if not event:
            return None
        chars = _float(event.attrs, "chars_per_min")
        if chars is None or chars < 0:
            return None
        return self._result(chars, [event.id])


class DiscoveredSignal:
    """发现回路动态注册的信号：过去 30 分钟是否出现签名的模式。

    签名是事件类型列表，可附带一个约束标记：
    - `@daily:<hour>` / `@weekly:<weekday>:<hour>`：周期相位；
    - `@pre`：前导信号（运行时与组合信号一致，关联价值由离线挖掘决定）。
    多类型签名按“全部出现”判定。
    """

    version = "2"

    def __init__(self, signal_id: str, signature: list[str]):
        self.id = f"discovered.{signal_id}"
        self.signal_id = signal_id
        self.signature = [s for s in signature if s]
        self.types = [s for s in self.signature if not s.startswith("@")]
        daily = next((s for s in self.signature if s.startswith("@daily:")), None)
        weekly = next((s for s in self.signature if s.startswith("@weekly:")), None)
        self.daily_hour = int(daily.split(":")[1]) if daily else None
        self.weekly_phase: tuple[int, int] | None = None
        if weekly:
            _, weekday, hour = weekly.split(":")
            self.weekly_phase = (int(weekday), int(hour))

    def extract(self, window: Window) -> FeatureValue | None:
        moment = datetime.fromtimestamp(window.now_ms / 1000, tz=window.tz)
        if self.daily_hour is not None and moment.hour != self.daily_hour:
            return FeatureValue(self.id, 0.0, [], self.signal_id)
        if self.weekly_phase is not None and (moment.weekday(), moment.hour) != self.weekly_phase:
            return FeatureValue(self.id, 0.0, [], self.signal_id)
        hits = [e for e in window.events if e.type in self.types]
        if not hits:
            return FeatureValue(self.id, 0.0, [], self.signal_id)
        if len(self.types) > 1 and {e.type for e in hits} != set(self.types):
            return FeatureValue(self.id, 0.0, [], self.signal_id)
        return FeatureValue(self.id, 1.0, [hits[-1].id], self.signal_id)


BUILTIN_EXTRACTORS: list[FeatureExtractor] = [
    TimeOfDay(), BatteryPct(), Charging(), ScreenOn(), ScreenRatio(), UsageSwitches(),
    UsageFgMinutes(), NotifCount(), NotifHighRatio(), MotionStillRatio(), Steps(),
    AudioEnergy(), LightLux(), Rhythm(),
]


class FeatureRegistry:
    """world-model 不硬编码信号清单，只遍历注册表。"""

    def __init__(self) -> None:
        self._extractors: dict[str, FeatureExtractor] = {}
        for extractor in BUILTIN_EXTRACTORS:
            self._extractors[extractor.id] = extractor
        self._version = self._compute_version()

    def _compute_version(self) -> str:
        digest = hashlib.sha1(";".join(sorted(self._extractors)).encode()).hexdigest()[:8]
        return f"fv:{digest}"

    @property
    def version(self) -> str:
        return self._version

    def register(self, extractor: FeatureExtractor) -> None:
        self._extractors[extractor.id] = extractor
        self._version = self._compute_version()

    def retire(self, feature_id: str) -> None:
        if self._extractors.pop(feature_id, None) is not None:
            self._version = self._compute_version()

    def all(self) -> list[FeatureExtractor]:
        return list(self._extractors.values())

    def extract(self, window: Window) -> tuple[dict[str, float], dict[str, list[str]], list[str]]:
        values: dict[str, float] = {}
        evidence: dict[str, list[str]] = {}
        signals_used: list[str] = []
        for extractor in self.all():
            result = extractor.extract(window)
            if result is None:
                continue
            values[result.feature_id] = result.value
            evidence[result.feature_id] = result.evidence
            if result.signal_id and result.value > 0:
                signals_used.append(result.signal_id)
        return values, evidence, signals_used

    def load_discovered(self, rows: list) -> None:
        for row in rows:
            try:
                signature = json.loads(row["signature_json"])
            except json.JSONDecodeError:
                continue
            self.register(DiscoveredSignal(row["signal_id"], signature))


async def load_stats(db: Database, account_id: str) -> dict[str, tuple[int, float, float]]:
    rows = await db.fetchall(
        "SELECT feature_id, n, mean, m2 FROM feature_stats WHERE account_id=?", (account_id,)
    )
    return {row["feature_id"]: (row["n"], row["mean"], row["m2"]) for row in rows}


def zscore(feature_id: str, value: float, stat: tuple[int, float, float] | None) -> float:
    n, mean, m2 = stat if stat else (0, 0.0, 0.0)
    if n >= 10:
        std = math.sqrt(m2 / (n - 1)) if n > 1 else 0.0
        if std > 1e-9:
            return max(-3.0, min(3.0, (value - mean) / std))
    lo, hi = HEURISTIC_RANGES.get(feature_id, (0.0, 1.0))
    if hi - lo < 1e-9:
        return 0.0
    ratio = (value - lo) / (hi - lo)
    return max(-1.0, min(1.0, 2.0 * ratio - 1.0))


async def update_stats(db: Database, account_id: str, values: dict[str, float], at_ms: int) -> None:
    """Welford 增量更新；只更新本次非缺失的特征。"""
    for feature_id, value in values.items():
        row = await db.fetchone(
            "SELECT n, mean, m2 FROM feature_stats WHERE account_id=? AND feature_id=?",
            (account_id, feature_id),
        )
        if row:
            n, mean, m2 = row["n"], row["mean"], row["m2"]
        else:
            n, mean, m2 = 0, 0.0, 0.0
        n += 1
        delta = value - mean
        mean += delta / n
        m2 += delta * (value - mean)
        await db.execute(
            "INSERT INTO feature_stats(account_id, feature_id, n, mean, m2, updated_at_ms)"
            " VALUES (?,?,?,?,?,?) ON CONFLICT(account_id, feature_id) DO UPDATE SET"
            " n=excluded.n, mean=excluded.mean, m2=excluded.m2, updated_at_ms=excluded.updated_at_ms",
            (account_id, feature_id, n, mean, m2, at_ms),
        )
