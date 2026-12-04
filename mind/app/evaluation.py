from __future__ import annotations

import json

from .audit import log
from .db import Database
from .ids import now_ms, ulid

# ProactiveAgent 的四象限在端侧跑不出人工标注，这里用可审计的代理标签：
# - CD: 主动提案 + 用户接受（OPENED/REPLIED）
# - FA: 主动提案 + 有投递证据的用户拒绝/忽略或过期无反馈
# - MN: 静默 + 随后 15 分钟内用户主动提出需求（消息代理标签）
# - NR: 静默 + 无需求
# - unseen: 提案过期且无投递证据，单列，不计 FA
NEED_KEYWORDS = (
    "帮", "怎么", "能不能", "可不可以", "要不要", "计划", "安排", "待办", "提醒",
    "记得", "查", "找", "写", "做", "累", "烦", "焦虑", "睡不着", "怎么办",
    "?", "？",
)
NEED_WINDOW_MS = 15 * 60 * 1000
EVAL_DAYS = 14
MIN_PROPOSED = 8
MIN_NEED_SAMPLES = 5
MIN_NEW_SAMPLES = 4
GATE_COOLDOWN_MS = 6 * 3600 * 1000
GATE_STALE_MS = 24 * 3600 * 1000
GATE_DEFAULT = 0.30
GATE_MIN = 0.15
GATE_MAX = 0.85
GATE_STEP = 0.05
GATE_STALE_DECAY = 0.05
EVAL_DEBOUNCE_MS = 10 * 60 * 1000
POLICY_VERSION = "proactive-v2"

EVALUABLE_SILENT_REASONS = ("below_gate", "probability_gate")


def is_need_text(text: str) -> bool:
    text = (text or "").strip()
    return len(text) >= 3 and any(keyword in text for keyword in NEED_KEYWORDS)


def _ratio(numerator: int, denominator: int) -> float:
    return numerator / denominator if denominator > 0 else 0.0


def compute_metrics(cd: int, fa: int, mn: int, nr: int) -> dict:
    """与 ProactiveAgent 的 ProactiveBench 对齐的指标定义。"""
    precision = _ratio(cd, cd + fa)
    recall = _ratio(cd, cd + mn)
    f1 = _ratio(2 * precision * recall, precision + recall)
    total = cd + fa + mn + nr
    return {
        "episodes": total,
        "cd": cd,
        "fa": fa,
        "mn": mn,
        "nr": nr,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "accuracy": round(_ratio(cd + nr, total), 4),
        "false_alarm_rate": round(_ratio(fa, fa + nr), 4),
    }


class EvaluationEngine:
    def __init__(self, db: Database):
        self.db = db

    async def gate(self, account_id: str) -> float:
        row = await self.db.fetchone("SELECT v FROM kv WHERE k=?", (f"eval_gate:{account_id}",))
        try:
            return float(row["v"]) if row else GATE_DEFAULT
        except (TypeError, ValueError):
            return GATE_DEFAULT

    async def _set_gate(self, account_id: str, value: float) -> None:
        await self.db.execute(
            "INSERT INTO kv(k,v) VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
            (f"eval_gate:{account_id}", f"{value:.4f}"),
        )

    async def latest(self, account_id: str) -> dict:
        row = await self.db.fetchone(
            "SELECT * FROM evaluation_runs WHERE account_id=? ORDER BY ts_ms DESC LIMIT 1",
            (account_id,),
        )
        gate = await self.gate(account_id)
        state = await self._state(account_id)
        if not row:
            return {"gate": round(gate, 4), "latest": None, "state": state}
        return {"gate": round(gate, 4), "latest": self._row_to_dict(row), "state": state}

    async def history(self, account_id: str, limit: int = 10) -> list[dict]:
        rows = await self.db.fetchall(
            "SELECT * FROM evaluation_runs WHERE account_id=? ORDER BY ts_ms DESC LIMIT ?",
            (account_id, limit),
        )
        return [self._row_to_dict(row) for row in rows]

    @staticmethod
    def _row_to_dict(row) -> dict:
        details = {}
        try:
            details = json.loads(row["details_json"] or "{}")
        except json.JSONDecodeError:
            pass
        return {
            "id": row["id"],
            "ts_ms": row["ts_ms"],
            "window_days": row["window_days"],
            "episodes": row["episodes"],
            "cd": row["cd"],
            "fa": row["fa"],
            "mn": row["mn"],
            "nr": row["nr"],
            "delta": {
                "cd": row["delta_cd"] if "delta_cd" in row.keys() else 0,
                "fa": row["delta_fa"] if "delta_fa" in row.keys() else 0,
                "mn": row["delta_mn"] if "delta_mn" in row.keys() else 0,
                "nr": row["delta_nr"] if "delta_nr" in row.keys() else 0,
            },
            "precision": round(row["precision"], 4),
            "recall": round(row["recall"], 4),
            "f1": round(row["f1"], 4),
            "accuracy": round(row["accuracy"], 4),
            "false_alarm_rate": round(row["false_alarm_rate"], 4),
            "gate_before": round(row["gate_before"], 4),
            "gate_after": round(row["gate_after"], 4),
            "policy_version": row["policy_version"] if "policy_version" in row.keys() else "",
            "details": details,
        }

    async def _state(self, account_id: str) -> dict:
        row = await self.db.fetchone(
            "SELECT * FROM evaluation_state WHERE account_id=?", (account_id,)
        )
        if not row:
            return {
                "policy_version": POLICY_VERSION,
                "cd": 0, "fa": 0, "mn": 0, "nr": 0, "unseen": 0,
                "last_decision_ts_ms": 0, "last_gate_adjust_ms": 0,
            }
        return {
            "policy_version": row["policy_version"],
            "cd": row["cd"], "fa": row["fa"], "mn": row["mn"], "nr": row["nr"],
            "unseen": row["unseen"],
            "last_decision_ts_ms": row["last_decision_ts_ms"],
            "last_gate_adjust_ms": row["last_gate_adjust_ms"],
        }

    async def _save_state(self, account_id: str, state: dict, now: int) -> None:
        await self.db.execute(
            "INSERT INTO evaluation_state(account_id, policy_version, cd, fa, mn, nr, unseen,"
            " last_decision_ts_ms, last_gate_adjust_ms, updated_at_ms) VALUES (?,?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(account_id) DO UPDATE SET policy_version=excluded.policy_version,"
            " cd=excluded.cd, fa=excluded.fa, mn=excluded.mn, nr=excluded.nr, unseen=excluded.unseen,"
            " last_decision_ts_ms=excluded.last_decision_ts_ms,"
            " last_gate_adjust_ms=excluded.last_gate_adjust_ms, updated_at_ms=excluded.updated_at_ms",
            (
                account_id, state["policy_version"], state["cd"], state["fa"], state["mn"],
                state["nr"], state["unseen"], state["last_decision_ts_ms"],
                state["last_gate_adjust_ms"], now,
            ),
        )

    async def _need_events(self, account_id: str, start_ms: int) -> list[int]:
        rows = await self.db.fetchall(
            "SELECT content, ts_ms FROM messages WHERE account_id=? AND role='user' AND ts_ms>=?",
            (account_id, start_ms),
        )
        return sorted(row["ts_ms"] for row in rows if is_need_text(row["content"]))

    async def _has_delivery_evidence(self, row) -> bool:
        """投递证据：服务端已发送过，或 TTL 内有屏幕点亮事件；否则只能记 unseen。"""
        if row["sent_at_ms"] is not None:
            return True
        hit = await self.db.fetchone(
            "SELECT 1 FROM events WHERE account_id=? AND type='sys.screen'"
            " AND ts_ms BETWEEN ? AND ? AND json_extract(attrs_json, '$.on')='true' LIMIT 1",
            (row["account_id"], row["created_at_ms"], row["expires_at_ms"]),
        )
        return hit is not None

    async def _finalize_unconsumed(self, account_id: str, start: int, now: int) -> list[dict]:
        """只消费尚未进入台账的决策；每条决策最多计一次。"""
        consumed = {
            row["decision_id"]
            for row in await self.db.fetchall(
                "SELECT decision_id FROM evaluation_consumed WHERE account_id=?", (account_id,)
            )
        }
        raw = [
            dict(row)
            for row in await self.db.fetchall(
                "SELECT d.id AS decision_id, d.ts_ms AS decision_ts, d.situation_id, d.proposed,"
                " d.reason, d.intent_id, i.status, i.expires_at_ms, i.created_at_ms, i.sent_at_ms,"
                " i.account_id,"
                " (SELECT f.reaction FROM feedback f WHERE f.intent_id=i.id ORDER BY f.ts_ms DESC LIMIT 1)"
                " AS reaction"
                " FROM policy_decisions d LEFT JOIN intents i ON i.id=d.intent_id"
                " WHERE d.account_id=? AND d.ts_ms>=? ORDER BY d.ts_ms",
                (account_id, start),
            )
        ]
        new_rows: list[dict] = []
        for row in raw:
            if row["decision_id"] in consumed:
                continue
            if row["proposed"]:
                if row["reaction"] is not None:
                    quadrant = "cd" if row["reaction"] in (1, 2) else "fa"
                elif row["status"] in ("expired", "failed") and (row["expires_at_ms"] or 0) < now:
                    quadrant = "fa" if await self._has_delivery_evidence(row) else "unseen"
                else:
                    continue
                new_rows.append({"decision_id": row["decision_id"], "ts_ms": row["decision_ts"],
                                 "quadrant": quadrant, "situation_id": row["situation_id"]})
            else:
                if row["reason"] not in EVALUABLE_SILENT_REASONS:
                    continue
                if row["decision_ts"] > now - NEED_WINDOW_MS:
                    continue  # 需求窗口还没走完，下一轮再判
                quadrant = "mn" if await self._silent_has_need(account_id, row["decision_id"],
                                                               row["decision_ts"]) else "nr"
                new_rows.append({"decision_id": row["decision_id"], "ts_ms": row["decision_ts"],
                                 "quadrant": quadrant, "situation_id": row["situation_id"]})
        return new_rows

    async def _silent_has_need(self, account_id: str, decision_id: str, decision_ts: int) -> bool:
        """需求只归因给之前最近的一次静默决策，避免一次需求被多次计入 MN。"""
        next_silent = await self.db.fetchone(
            "SELECT MIN(ts_ms) AS ts FROM policy_decisions"
            " WHERE account_id=? AND proposed=0 AND reason IN (?,?) AND ts_ms>?",
            (account_id, *EVALUABLE_SILENT_REASONS, decision_ts),
        )
        upper = decision_ts + NEED_WINDOW_MS
        if next_silent and next_silent["ts"] is not None:
            upper = min(upper, next_silent["ts"])
        row = await self.db.fetchone(
            "SELECT 1 FROM messages WHERE account_id=? AND role='user' AND ts_ms>? AND ts_ms<=?"
            " ORDER BY ts_ms LIMIT 1",
            (account_id, decision_ts, upper),
        )
        if not row:
            return False
        rows = await self.db.fetchall(
            "SELECT content FROM messages WHERE account_id=? AND role='user' AND ts_ms>? AND ts_ms<=?",
            (account_id, decision_ts, upper),
        )
        return any(is_need_text(item["content"]) for item in rows)

    async def _record_consumed(self, account_id: str, rows: list[dict], now: int) -> None:
        await self.db.executemany(
            "INSERT OR IGNORE INTO evaluation_consumed(decision_id, account_id, decision_ts_ms,"
            " evaluated_at_ms, quadrant) VALUES (?,?,?,?,?)",
            [(row["decision_id"], account_id, row["ts_ms"], now, row["quadrant"]) for row in rows],
        )

    async def run(self, account_id: str, days: int = EVAL_DAYS, persist: bool = True) -> dict:
        now = now_ms()
        start = now - days * 86400 * 1000
        gate_before = await self.gate(account_id)
        state = await self._state(account_id)
        if state["policy_version"] and state["policy_version"] != POLICY_VERSION:
            # 策略版本切换后重新累计，避免旧版本的样本继续影响新闸值。
            state.update({"cd": 0, "fa": 0, "mn": 0, "nr": 0, "unseen": 0,
                          "last_gate_adjust_ms": 0, "policy_version": POLICY_VERSION})
        deltas = await self._finalize_unconsumed(account_id, start, now)

        delta = {
            quadrant: sum(1 for item in deltas if item["quadrant"] == quadrant)
            for quadrant in ("cd", "fa", "mn", "nr", "unseen")
        }
        if persist and deltas:
            await self._record_consumed(account_id, deltas, now)

        new_state = {
            "policy_version": POLICY_VERSION,
            "cd": state["cd"] + delta["cd"],
            "fa": state["fa"] + delta["fa"],
            "mn": state["mn"] + delta["mn"],
            "nr": state["nr"] + delta["nr"],
            "unseen": state["unseen"] + delta["unseen"],
            "last_decision_ts_ms": max(
                [state["last_decision_ts_ms"]] + [item["ts_ms"] for item in deltas]
            ),
            "last_gate_adjust_ms": state["last_gate_adjust_ms"],
        }
        metrics = compute_metrics(new_state["cd"], new_state["fa"], new_state["mn"], new_state["nr"])
        gate_after, gate_reason, adjusted = self._next_gate(
            gate_before, new_state, new_state["last_gate_adjust_ms"], now, sum(delta.values()) - delta["unseen"]
        )
        if adjusted:
            new_state["last_gate_adjust_ms"] = now

        situation_stats = self._situation_stats(deltas)

        details = {
            "need_window_ms": NEED_WINDOW_MS,
            "evaluable_silent_reasons": list(EVALUABLE_SILENT_REASONS),
            "gate_reason": gate_reason,
            "policy_version": POLICY_VERSION,
            "delta": delta,
            "consumed_decisions": len(deltas),
            "cumulative": {
                "cd": new_state["cd"], "fa": new_state["fa"],
                "mn": new_state["mn"], "nr": new_state["nr"], "unseen": new_state["unseen"],
            },
            "gate_stale_ms": GATE_STALE_MS,
            "situation_stats": situation_stats,
            "updater_note": "单一更新器：policies 权重只由 Learning 更新；评测只更新全局闸值与统计。",
            "label_note": "代理标签：用户消息/反馈，不是人工标注；预算、静默、角色间隔不计入 MN/NR；"
                          "过期且无投递证据的提案记为 unseen。",
        }
        if persist:
            run_id = ulid(now)
            await self.db.execute(
                "INSERT INTO evaluation_runs(id, account_id, ts_ms, window_days, episodes, cd, fa, mn, nr,"
                " precision, recall, f1, accuracy, false_alarm_rate, gate_before, gate_after, details_json,"
                " policy_version, delta_cd, delta_fa, delta_mn, delta_nr)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    run_id, account_id, now, days, metrics["episodes"], metrics["cd"], metrics["fa"],
                    metrics["mn"], metrics["nr"], metrics["precision"], metrics["recall"],
                    metrics["f1"], metrics["accuracy"], metrics["false_alarm_rate"],
                    gate_before, gate_after, json.dumps(details, ensure_ascii=False), POLICY_VERSION,
                    delta["cd"], delta["fa"], delta["mn"], delta["nr"],
                ),
            )
            await self._save_state(account_id, new_state, now)
            await self._set_gate(account_id, gate_after)
            if adjusted:
                await log(self.db, account_id, "system", "eval.gate_adjust", "policy_gate", account_id)
            await log(self.db, account_id, "system", "eval.run", "evaluation_run", run_id)
            await self.db.execute(
                "INSERT INTO kv(k,v) VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                (f"eval_last_ms:{account_id}", str(now)),
            )
        return {
            "id": "preview",
            **metrics,
            "unseen": new_state["unseen"],
            "gate_before": round(gate_before, 4),
            "gate_after": round(gate_after, 4),
            "delta": delta,
            "details": details,
        }

    @staticmethod
    def _next_gate(gate: float, state: dict, last_adjust_ms: int, now: int,
                   new_samples: int) -> tuple[float, str, bool]:
        if new_samples <= 0:
            if now - (last_adjust_ms or 0) >= GATE_STALE_MS:
                moved = gate + (GATE_DEFAULT - gate) * GATE_STALE_DECAY
                return round(max(GATE_MIN, min(GATE_MAX, moved)), 4), "stale_decay", True
            return gate, "no_new_samples", False
        if new_samples < MIN_NEW_SAMPLES:
            return gate, "insufficient_delta", False
        if now - last_adjust_ms < GATE_COOLDOWN_MS:
            return gate, "cooldown", False
        if state["cd"] + state["fa"] < MIN_PROPOSED:
            return gate, "insufficient_samples", False
        precision = _ratio(state["cd"], state["cd"] + state["fa"])
        recall = _ratio(state["cd"], state["cd"] + state["mn"])
        if precision < 0.5:
            step = 0.10 if precision < 0.3 else GATE_STEP
            return round(min(GATE_MAX, gate + step), 4), "low_precision", True
        if precision >= 0.75 and (state["cd"] + state["mn"]) >= MIN_NEED_SAMPLES and recall < 0.5:
            return round(max(GATE_MIN, gate - GATE_STEP), 4), "low_recall", True
        return gate, "dead_band", False

    @staticmethod
    def _situation_stats(deltas: list[dict]) -> dict[str, dict]:
        """只统计本轮新增样本，不再改写 policies，避免与 Learning 双重调整。"""
        stats: dict[str, dict] = {}
        for item in deltas:
            if item["quadrant"] not in ("cd", "fa"):
                continue
            situation_id = item["situation_id"] or ""
            entry = stats.setdefault(situation_id, {"cd": 0, "fa": 0, "n": 0})
            entry["n"] += 1
            entry["cd" if item["quadrant"] == "cd" else "fa"] += 1
        return stats

    async def reset_gate(self, account_id: str) -> float:
        """MED-8：闸值回滚入口。重置累计样本，旧决策不会在下一轮被重新计罚。"""
        now = now_ms()
        state = await self._state(account_id)
        state.update({"cd": 0, "fa": 0, "mn": 0, "nr": 0, "unseen": 0,
                      "last_gate_adjust_ms": now, "policy_version": POLICY_VERSION})
        await self._save_state(account_id, state, now)
        await self._set_gate(account_id, GATE_DEFAULT)
        await log(self.db, account_id, "user", "eval.gate_reset", "policy_gate", account_id)
        return GATE_DEFAULT

    async def maybe_run(self, account_id: str) -> dict | None:
        row = await self.db.fetchone("SELECT v FROM kv WHERE k=?", (f"eval_last_ms:{account_id}",))
        if row:
            try:
                last = int(row["v"])
            except ValueError:
                last = 0
            if now_ms() - last < EVAL_DEBOUNCE_MS:
                return None
        return await self.run(account_id)


async def get_gate(db: Database, account_id: str) -> float:
    """policy 在开口前读取的学习闸值；由评测回路自适应调整。"""
    return await EvaluationEngine(db).gate(account_id)
