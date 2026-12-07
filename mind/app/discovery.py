from __future__ import annotations

import hashlib
import json
import math
from collections import Counter, defaultdict
from datetime import datetime
from bisect import bisect_left
from zoneinfo import ZoneInfo

from .db import Database
from .ids import now_ms, ulid

WINDOW_MS = 30 * 60 * 1000
TRAIN_DAYS = 7
HOLDOUT_DAYS = 7
MIN_EXPOSURE = 30
MIN_SUPPORT = 3
MIN_HOLDOUT_EXPOSURE = 5
MAX_SIGNAL_WEIGHT = 0.2
MAX_TOTAL_DISCOVERED = 0.4

# 组合/周期/前导信号的样本门槛低于单类型关联：模式本身更稀疏。
MIN_PATTERN_EXPOSURE = 5
MIN_PATTERN_SUPPORT = 2
COMBO_BUCKET_MS = 30 * 60 * 1000
MIN_COMBO_BUCKET_SUPPORT = 3
MAX_COMBO_CANDIDATES = 20
MAX_SIGNATURE_CANDIDATES = 60
PERIODIC_LAGS = (24, 168, 12)  # 小时：日、周、半日
MIN_PERIODIC_OCCURRENCES = 12
PERIODIC_ACF_MIN = 0.25
MAX_PERIODIC_SIGNALS = 3
PRECURSOR_LEAD_MS = 10 * 60 * 1000
MIN_CHANGE_POINTS = 2
PRECURSOR_LIFT_MIN = 1.5
MAX_PRECURSOR_SIGNALS = 3


def _canonical(signature: list[str]) -> str:
    return json.dumps(sorted(signature), ensure_ascii=False)


def _signature_types(signature: list[str]) -> list[str]:
    return [item for item in signature if item and not item.startswith("@")]


def _signature_kind(signature: list[str]) -> str:
    if any(item.startswith("@daily:") or item.startswith("@weekly:") for item in signature):
        return "periodic"
    if "@pre" in signature:
        return "precursor"
    return "combo" if len(_signature_types(signature)) > 1 else "type"


def _signal_id(account_id: str, signature: list[str]) -> str:
    digest = hashlib.sha1(f"{account_id}:{_canonical(signature)}".encode()).hexdigest()[:6]
    return f"sig_{digest}"


def _lift(support: int, exposure: int, replied: int, total: int) -> float:
    p_type = (support + 1) / (exposure + 2)  # Beta(1,1) 先验平滑
    p_base = (replied + 1) / (total + 2)
    return p_type / p_base if p_base > 0 else 0.0


class _EventIndex:
    """按 type 建时间索引，供候选签名在意图窗口内做存在性判断。"""

    def __init__(self, rows: list[tuple[str, int]]):
        self.by_type: dict[str, list[int]] = defaultdict(list)
        for event_type, ts in rows:
            self.by_type[event_type].append(ts)
        for stamps in self.by_type.values():
            stamps.sort()

    def has(self, event_type: str, start_ms: int, end_ms: int) -> bool:
        stamps = self.by_type.get(event_type) or []
        index = bisect_left(stamps, start_ms)
        return index < len(stamps) and stamps[index] <= end_ms

    def has_all(self, types: list[str], start_ms: int, end_ms: int) -> bool:
        return all(self.has(event_type, start_ms, end_ms) for event_type in types)


def _matches(signature: list[str], index: _EventIndex, created_ms: int, tz: ZoneInfo) -> bool:
    types = _signature_types(signature)
    if not types or not index.has_all(types, created_ms - WINDOW_MS, created_ms):
        return False
    phase = next(
        (item for item in signature if item.startswith("@daily:") or item.startswith("@weekly:")),
        None,
    )
    if phase is None:
        return True
    moment = datetime.fromtimestamp(created_ms / 1000, tz=tz)
    if phase.startswith("@daily:"):
        return moment.hour == int(phase.split(":")[1])
    _, weekday, hour = phase.split(":")
    return moment.weekday() == int(weekday) and moment.hour == int(hour)


class _FPNode:
    __slots__ = ("name", "count", "parent", "children", "link")

    def __init__(self, name: str | None, parent: "_FPNode | None"):
        self.name = name
        self.count = 0
        self.parent = parent
        self.children: dict[str, _FPNode] = {}
        self.link: _FPNode | None = None


def _build_fp_tree(transactions: list[list[str]], min_support: int):
    counts: Counter[str] = Counter()
    for items in transactions:
        counts.update(items)
    frequent = {item: count for item, count in counts.items() if count >= min_support}
    if not frequent:
        return None, None
    order = {
        item: rank
        for rank, (item, _) in enumerate(
            sorted(frequent.items(), key=lambda pair: (-pair[1], pair[0]))
        )
    }
    root = _FPNode(None, None)
    header: dict[str, list] = {item: [count, None, None] for item, count in frequent.items()}
    for items in transactions:
        ranked = sorted({item for item in items if item in frequent}, key=order.get)
        node = root
        for item in ranked:
            child = node.children.get(item)
            if child is None:
                child = _FPNode(item, node)
                node.children[item] = child
                head, tail = header[item][1], header[item][2]
                if head is None:
                    header[item][1] = child
                else:
                    tail.link = child
                header[item][2] = child
            child.count += 1
            node = child
    return header, root


def _mine_fp_tree(header: dict[str, list], prefix: tuple[str, ...], min_support: int,
                  results: list[tuple[tuple[str, ...], int]], max_len: int) -> None:
    for item in sorted(header, key=lambda name: header[name][0]):
        support = header[item][0]
        itemset = prefix + (item,)
        results.append((itemset, support))
        if len(itemset) >= max_len:
            continue
        paths: list[tuple[list[str], int]] = []
        node = header[item][1]
        while node is not None:
            path: list[str] = []
            parent = node.parent
            while parent is not None and parent.name is not None:
                path.append(parent.name)
                parent = parent.parent
            if path:
                paths.append((path, node.count))
            node = node.link
        if not paths:
            continue
        sub_transactions: list[list[str]] = []
        for path, count in paths:
            sub_transactions.extend([path] * count)
        sub_header, _ = _build_fp_tree(sub_transactions, min_support)
        if sub_header:
            _mine_fp_tree(sub_header, itemset, min_support, results, max_len)


def _mine_combos(event_rows: list[tuple[str, int]], train_start: int) -> list[list[str]]:
    """30 分钟桶内做 FP-growth，取 2–3 元频繁项集作为组合候选。"""
    buckets: dict[int, set[str]] = defaultdict(set)
    for event_type, ts in event_rows:
        if ts < train_start:
            continue
        buckets[(ts - train_start) // COMBO_BUCKET_MS].add(event_type)
    transactions = [sorted(items) for items in buckets.values() if items]
    if not transactions:
        return []
    header, _ = _build_fp_tree(transactions, MIN_COMBO_BUCKET_SUPPORT)
    if not header:
        return []
    mined: list[tuple[tuple[str, ...], int]] = []
    _mine_fp_tree(header, (), MIN_COMBO_BUCKET_SUPPORT, mined, 3)
    seen: set[str] = set()
    ranked: list[tuple[int, list[str]]] = []
    for itemset, support in mined:
        if not 2 <= len(itemset) <= 3:
            continue
        signature = sorted(itemset)
        key = _canonical(signature)
        if key in seen:
            continue
        seen.add(key)
        ranked.append((support, signature))
    ranked.sort(key=lambda pair: -pair[0])
    return [signature for _, signature in ranked[:MAX_COMBO_CANDIDATES]]


def _mine_periodic(event_rows: list[tuple[str, int]], tz: ZoneInfo) -> list[list[str]]:
    """对每个事件类型的按小时序列做自相关，识别日/周/半日节律。"""
    by_type: dict[str, list[int]] = defaultdict(list)
    for event_type, ts in event_rows:
        by_type[event_type].append(ts)
    results: list[tuple[float, list[str]]] = []
    for event_type, stamps in by_type.items():
        if len(stamps) < MIN_PERIODIC_OCCURRENCES:
            continue
        start = stamps[0]
        buckets = (stamps[-1] - start) // 3600000 + 1
        if buckets < 48:
            continue
        series = [0] * buckets
        for ts in stamps:
            series[(ts - start) // 3600000] = 1
        mean = sum(series) / buckets
        variance = sum((value - mean) ** 2 for value in series)
        if variance <= 1e-9:
            continue
        best_lag, best_acf = 0, 0.0
        for lag in PERIODIC_LAGS:
            if buckets <= lag + 1:
                continue
            numerator = sum((series[i] - mean) * (series[i - lag] - mean) for i in range(lag, buckets))
            acf = numerator / variance
            if acf > best_acf:
                best_lag, best_acf = lag, acf
        if best_lag == 0 or best_acf < PERIODIC_ACF_MIN:
            continue
        phase_counts: Counter = Counter()
        for ts in stamps:
            # 事件常出现在整点前后，按最近整点归相，避免 20:55 把日节律学成 20 点。
            shifted = datetime.fromtimestamp((ts + 1800000) / 1000, tz=tz)
            phase_counts[(shifted.weekday(), shifted.hour) if best_lag == 168 else shifted.hour] += 1
        phase, _ = phase_counts.most_common(1)[0]
        marker = f"@weekly:{phase[0]}:{phase[1]}" if best_lag == 168 else f"@daily:{phase}"
        results.append((best_acf, [event_type, marker]))
    results.sort(key=lambda pair: -pair[0])
    return [signature for _, signature in results[:MAX_PERIODIC_SIGNALS]]


async def _mine_precursors(db: Database, account_id: str, train_start: int, at: int,
                           index: _EventIndex) -> list[list[str]]:
    """状态突变（滑窗 z-score）前 10 分钟的事件类型 vs 基线，取提升最高的前导信号。"""
    rows = await db.fetchall(
        "SELECT ts_ms, vector_json FROM states WHERE account_id=? AND ts_ms>=? AND ts_ms<=?"
        " ORDER BY ts_ms",
        (account_id, train_start, at),
    )
    series: dict[str, list[tuple[int, float]]] = defaultdict(list)
    for row in rows:
        try:
            vector = json.loads(row["vector_json"])
        except json.JSONDecodeError:
            continue
        for key in ("availability", "energy"):
            value = vector.get(key)
            if key == "availability" and isinstance(value, str):
                value = {"open": 1.0, "cautious": 0.5, "resting": 0.0}.get(value)
            if isinstance(value, (int, float)):
                series[key].append((row["ts_ms"], float(value)))

    change_points: list[int] = []
    for points in series.values():
        if len(points) < 16:
            continue
        values = [value for _, value in points]
        for i in range(12, len(values)):
            window = values[i - 12:i]
            mean = sum(window) / len(window)
            std = math.sqrt(sum((value - mean) ** 2 for value in window) / len(window))
            if std < 0.05:
                continue
            if abs((values[i] - mean) / std) < 1.8:
                continue
            ts = points[i][0]
            if not change_points or ts - change_points[-1] >= 30 * 60 * 1000:
                change_points.append(ts)
    if len(change_points) < MIN_CHANGE_POINTS:
        return []

    hits: Counter[str] = Counter()
    for ts in change_points:
        start = ts - PRECURSOR_LEAD_MS
        for event_type in index.by_type:
            if index.has(event_type, start, ts):
                hits[event_type] += 1

    total_windows = max(1, (at - train_start) // PRECURSOR_LEAD_MS)
    candidates: list[tuple[float, list[str]]] = []
    for event_type, count in hits.items():
        if count < MIN_CHANGE_POINTS:
            continue
        p_pre = count / len(change_points)
        p_base = min(1.0, len(index.by_type.get(event_type, [])) / total_windows)
        if p_base <= 0:
            continue
        lift = p_pre / p_base
        if lift >= PRECURSOR_LIFT_MIN:
            candidates.append((lift, [event_type, "@pre"]))
    candidates.sort(key=lambda pair: -pair[0])
    return [signature for _, signature in candidates[:MAX_PRECURSOR_SIGNALS]]


async def run(db: Database, account_id: str, registry=None, at_ms: int | None = None) -> list[dict]:
    """每日离线任务：单类型关联 + 组合/周期/前导挖掘 + holdout 假发现闸 + 权重注入。"""
    at = at_ms or now_ms()
    train_start = at - (TRAIN_DAYS + HOLDOUT_DAYS) * 86400 * 1000
    holdout_start = at - HOLDOUT_DAYS * 86400 * 1000

    intents = await db.fetchall(
        "SELECT i.id, i.created_at_ms, f.reaction FROM intents i"
        " JOIN feedback f ON f.intent_id = i.id"
        " WHERE i.account_id=? AND i.created_at_ms>=?",
        (account_id, train_start),
    )
    if not intents:
        return []
    train_intents = [row for row in intents if row["created_at_ms"] < holdout_start]
    holdout_intents = [row for row in intents if row["created_at_ms"] >= holdout_start]
    train_total = len(train_intents)
    train_replied = sum(1 for row in train_intents if row["reaction"] == 2)
    holdout_total = len(holdout_intents)
    holdout_replied = sum(1 for row in holdout_intents if row["reaction"] == 2)
    if len(intents) < MIN_EXPOSURE:
        return []

    account = await db.fetchone("SELECT tz FROM accounts WHERE id=?", (account_id,))
    tz = ZoneInfo(account["tz"] if account else "Asia/Shanghai")
    catalog = await db.fetchall("SELECT type FROM event_catalog WHERE account_id=?", (account_id,))
    event_rows = await db.fetchall(
        "SELECT type, ts_ms FROM events WHERE account_id=? AND ts_ms>=? AND ts_ms<=?"
        " AND deleted_at_ms IS NULL ORDER BY ts_ms",
        (account_id, train_start, at),
    )
    typed_events = [(row["type"], row["ts_ms"]) for row in event_rows]
    index = _EventIndex(typed_events)

    signatures: list[list[str]] = []
    signatures.extend(_mine_combos(typed_events, train_start))
    signatures.extend(_mine_periodic(typed_events, tz))
    signatures.extend(await _mine_precursors(db, account_id, train_start, at, index))
    signatures.extend([row["type"]] for row in catalog)

    seen: set[str] = set()
    unique: list[list[str]] = []
    for signature in signatures:
        key = _canonical(signature)
        if key in seen:
            continue
        seen.add(key)
        unique.append(signature)
    unique = unique[:MAX_SIGNATURE_CANDIDATES]

    results: list[dict] = []
    for signature in unique:
        kind = _signature_kind(signature)
        exposure = support = holdout_exposure = holdout_support = 0
        for intent in intents:
            created = intent["created_at_ms"]
            if not _matches(signature, index, created, tz):
                continue
            if created >= holdout_start:
                holdout_exposure += 1
                if intent["reaction"] == 2:
                    holdout_support += 1
            else:
                exposure += 1
                if intent["reaction"] == 2:
                    support += 1
        required_exposure = MIN_EXPOSURE if kind == "type" else MIN_PATTERN_EXPOSURE
        required_support = MIN_SUPPORT if kind == "type" else MIN_PATTERN_SUPPORT
        if exposure < required_exposure or support < required_support:
            continue
        train_lift = _lift(support, exposure, train_replied, train_total)
        holdout_lift = _lift(holdout_support, holdout_exposure, holdout_replied, holdout_total)
        qualified = train_lift > 1.0 and holdout_exposure >= MIN_HOLDOUT_EXPOSURE and holdout_lift > 1.0
        signal_id = _signal_id(account_id, signature)
        weight = min(MAX_SIGNAL_WEIGHT, 0.05 + 0.05 * math.log2(max(train_lift, 1.0) + 1.0))
        signature_json = json.dumps(signature, ensure_ascii=False)

        existing = await db.fetchone(
            "SELECT * FROM signal_candidates WHERE account_id=? AND signature_json=? LIMIT 1",
            (account_id, signature_json),
        )
        if existing:
            await db.execute(
                "UPDATE signal_candidates SET support=?, exposure=?, lift=?, status=?, updated_at_ms=? WHERE id=?",
                (support, exposure, round(train_lift, 4), "qualified" if qualified else "training_only",
                 at, existing["id"]),
            )
        else:
            await db.execute(
                "INSERT INTO signal_candidates(id, account_id, signature_json, target, support, exposure,"
                " lift, status, created_at_ms, updated_at_ms) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (ulid(at), account_id, signature_json, "REPLIED", support, exposure,
                 round(train_lift, 4), "qualified" if qualified else "training_only", at, at),
            )
        if not qualified:
            results.append({"signal_id": signal_id, "type": signature[0], "kind": kind,
                            "signature": signature, "status": "training_only",
                            "lift": round(train_lift, 3)})
            continue

        prior = await db.fetchone(
            "SELECT * FROM signal_weights WHERE account_id=? AND signal_id=?", (account_id, signal_id)
        )
        if prior and prior["status"] == "retired":
            continue
        old_weight = prior["weight"] if prior else 0.0
        if prior:
            await db.execute(
                "UPDATE signal_weights SET weight=?, sample_count=?, status=?, signature_json=?, updated_at_ms=?"
                " WHERE account_id=? AND signal_id=?",
                (weight, exposure, "active", signature_json, at, account_id, signal_id),
            )
        else:
            await db.execute(
                "INSERT INTO signal_weights(id, account_id, signal_id, signature_json, weight, sample_count,"
                " neg_streak, status, updated_at_ms) VALUES (?,?,?,?,?,?,?,?,?)",
                (ulid(at), account_id, signal_id, signature_json, weight, exposure, 0, "active", at),
            )
        await db.execute(
            "INSERT INTO signal_weights_history(id, account_id, signal_id, old_weight, new_weight, reason, ts_ms)"
            " VALUES (?,?,?,?,?,?,?)",
            (ulid(at), account_id, signal_id, old_weight, weight, "discovery_holdout", at),
        )
        if registry is not None:
            from .features import DiscoveredSignal

            registry.register(DiscoveredSignal(signal_id, signature))
        results.append({"signal_id": signal_id, "type": signature[0], "kind": kind,
                        "signature": signature, "status": "active",
                        "lift": round(train_lift, 3), "holdout_lift": round(holdout_lift, 3),
                        "weight": round(weight, 3), "support": support, "exposure": exposure})

    await _enforce_total_cap(db, account_id, at)
    return results


async def _enforce_total_cap(db: Database, account_id: str, at: int) -> None:
    rows = await db.fetchall(
        "SELECT * FROM signal_weights WHERE account_id=? AND status='active'", (account_id,)
    )
    total = sum(row["weight"] for row in rows)
    if total <= MAX_TOTAL_DISCOVERED or total <= 0:
        return
    scale = MAX_TOTAL_DISCOVERED / total
    for row in rows:
        new_weight = row["weight"] * scale
        await db.execute("UPDATE signal_weights SET weight=? WHERE id=?", (new_weight, row["id"]))
        await db.execute(
            "INSERT INTO signal_weights_history(id, account_id, signal_id, old_weight, new_weight, reason, ts_ms)"
            " VALUES (?,?,?,?,?,?,?)",
            (ulid(at), account_id, row["signal_id"], row["weight"], new_weight, "total_cap", at),
        )


async def active_signals(db: Database, account_id: str) -> list[dict]:
    rows = await db.fetchall(
        "SELECT signal_id, signature_json, weight, sample_count, status, updated_at_ms FROM signal_weights"
        " WHERE account_id=? AND status='active' ORDER BY weight DESC",
        (account_id,),
    )
    return [
        {
            "signal_id": row["signal_id"],
            "signature": json.loads(row["signature_json"]),
            "kind": _signature_kind(json.loads(row["signature_json"])),
            "weight": round(row["weight"], 3),
            "sample_count": row["sample_count"],
            "updated_at_ms": row["updated_at_ms"],
        }
        for row in rows
    ]
