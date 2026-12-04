from __future__ import annotations

import bisect
import json

from .audit import log
from .db import Database
from .ids import now_ms, ulid

# ProactiveAgent 的四象限在端侧跑不出人工标注，这里用可审计的代理标签：
# - CD: 主动提案 + 用户接受（OPENED/REPLIED）
# - FA: 主动提案 + 用户拒绝/忽略（IGNORED/DISMISSED/COMPLAINED 或过期无反馈）
# - MN: 静默 + 随后 15 分钟内用户主动提出需求（消息代理标签）
# - NR: 静默 + 无需求
NEED_KEYWORDS = (
    "帮", "怎么", "能不能", "可不可以", "要不要", "计划", "安排", "待办", "提醒",
    "记得", "查", "找", "写", "做", "累", "烦", "焦虑", "睡不着", "怎么办",
    "?", "？",
)
NEED_WINDOW_MS = 15 * 60 * 1000
EVAL_DAYS = 14
MIN_PROPOSED = 8
MIN_NEED_SAMPLES = 5
GATE_DEFAULT = 0.30
GATE_MIN = 0.15
GATE_MAX = 0.85
GATE_STEP = 0.05
EVAL_DEBOUNCE_MS = 10 * 60 * 1000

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
        if not row:
            return {"gate": round(gate, 4), "latest": None}
        return {"gate": round(gate, 4), "latest": self._row_to_dict(row)}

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
            "precision": round(row["precision"], 4),
            "recall": round(row["recall"], 4),
            "f1": round(row["f1"], 4),
            "accuracy": round(row["accuracy"], 4),
            "false_alarm_rate": round(row["false_alarm_rate"], 4),
            "gate_before": round(row["gate_before"], 4),
            "gate_after": round(row["gate_after"], 4),
            "details": details,
        }

    async def _need_events(self, account_id: str, start_ms: int) -> list[int]:
        rows = await self.db.fetchall(
            "SELECT content, ts_ms FROM messages WHERE account_id=? AND role='user' AND ts_ms>=?",
            (account_id, start_ms),
        )
        return sorted(row["ts_ms"] for row in rows if is_need_text(row["content"]))

    async def _proposed_episodes(self, account_id: str, start_ms: int) -> list[dict]:
        """只评测 policy 自己产生的提案；dev 强制意图不计入。"""
        rows = await self.db.fetchall(
            "SELECT d.id AS decision_id, d.ts_ms AS decision_ts, d.situation_id, i.id AS intent_id,"
            " i.status, i.expires_at_ms,"
            " (SELECT f.reaction FROM feedback f WHERE f.intent_id=i.id ORDER BY f.ts_ms DESC LIMIT 1) AS reaction"
            " FROM policy_decisions d JOIN intents i ON i.id=d.intent_id"
            " WHERE d.account_id=? AND d.proposed=1 AND d.ts_ms>=?",
            (account_id, start_ms),
        )
        episodes = []
        for row in rows:
            if row["reaction"] is not None:
                positive = row["reaction"] in (1, 2)
            elif row["status"] in ("expired", "failed") and row["expires_at_ms"] < now_ms():
                positive = False  # 过期未回应的主动开口按 FA 计
            else:
                continue
            episodes.append(
                {
                    "decision_id": row["decision_id"],
                    "ts_ms": row["decision_ts"],
                    "situation_id": row["situation_id"],
                    "intent_id": row["intent_id"],
                    "positive": positive,
                }
            )
        return episodes

    async def run(self, account_id: str, days: int = EVAL_DAYS, persist: bool = True) -> dict:
        now = now_ms()
        start = now - days * 86400 * 1000
        gate_before = await self.gate(account_id)

        proposed = await self._proposed_episodes(account_id, start)
        cd = sum(1 for episode in proposed if episode["positive"])
        fa = len(proposed) - cd

        silent = await self.db.fetchall(
            "SELECT id, ts_ms, situation_id FROM policy_decisions"
            " WHERE account_id=? AND proposed=0 AND ts_ms>=? AND reason IN (?,?) ORDER BY ts_ms",
            (account_id, start, *EVALUABLE_SILENT_REASONS),
        )
        silent = [dict(row) for row in silent]
        silent_ts = [row["ts_ms"] for row in silent]

        needs = await self._need_events(account_id, start)
        mn_decisions: set[str] = set()
        for need_ts in needs:
            # 一个需求只归因给之前 15 分钟内最近的一次静默决策，避免 5 分钟采样重复计入 MN
            index = bisect.bisect_right(silent_ts, need_ts) - 1
            if index >= 0 and need_ts - silent_ts[index] <= NEED_WINDOW_MS:
                mn_decisions.add(silent[index]["id"])
        mn = len(mn_decisions)
        nr = len(silent) - mn

        metrics = compute_metrics(cd, fa, mn, nr)
        gate_after = gate_before
        gate_reason = "insufficient_samples"
        if cd + fa >= MIN_PROPOSED:
            if metrics["precision"] < 0.5:
                gate_after = min(GATE_MAX, gate_before + (0.10 if metrics["precision"] < 0.3 else GATE_STEP))
                gate_reason = "low_precision"
            elif metrics["precision"] >= 0.75 and (cd + mn) >= MIN_NEED_SAMPLES and metrics["recall"] < 0.5:
                gate_after = max(GATE_MIN, gate_before - GATE_STEP)
                gate_reason = "low_recall"
        gate_after = round(gate_after, 4)

        situation_stats: dict[str, dict] = {}
        for episode in proposed:
            situation_id = episode["situation_id"] or ""
            stats = situation_stats.setdefault(situation_id, {"cd": 0, "fa": 0, "n": 0})
            stats["n"] += 1
            stats["cd" if episode["positive"] else "fa"] += 1
        situation_adjustments = await self._adjust_situations(account_id, situation_stats)

        details = {
            "need_window_ms": NEED_WINDOW_MS,
            "evaluable_silent_reasons": list(EVALUABLE_SILENT_REASONS),
            "gate_reason": gate_reason,
            "need_events": len(needs),
            "proposed_episodes": len(proposed),
            "silent_episodes": len(silent),
            "situation_stats": situation_stats,
            "situation_adjustments": situation_adjustments,
            "label_note": "代理标签：用户消息/反馈，不是人工标注；预算、静默、角色间隔不计入 MN/NR",
        }
        if persist:
            run_id = ulid(now)
            await self.db.execute(
                "INSERT INTO evaluation_runs(id, account_id, ts_ms, window_days, episodes, cd, fa, mn, nr,"
                " precision, recall, f1, accuracy, false_alarm_rate, gate_before, gate_after, details_json)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    run_id, account_id, now, days, metrics["episodes"], cd, fa, mn, nr,
                    metrics["precision"], metrics["recall"], metrics["f1"], metrics["accuracy"],
                    metrics["false_alarm_rate"], gate_before, gate_after,
                    json.dumps(details, ensure_ascii=False),
                ),
            )
            if abs(gate_after - gate_before) > 1e-9:
                await self._set_gate(account_id, gate_after)
                await log(self.db, account_id, "system", "eval.gate_adjust", "policy_gate", account_id)
            else:
                await self._set_gate(account_id, gate_after)
            await log(self.db, account_id, "system", "eval.run", "evaluation_run", run_id)
            await self.db.execute(
                "INSERT INTO kv(k,v) VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                (f"eval_last_ms:{account_id}", str(now)),
            )
        return {
            "id": "preview",
            **metrics,
            "gate_before": round(gate_before, 4),
            "gate_after": gate_after,
            "details": details,
        }

    async def _adjust_situations(self, account_id: str, stats: dict[str, dict]) -> list[dict]:
        adjustments = []
        for situation_id, item in stats.items():
            if not situation_id or item["n"] < 5:
                continue
            policy = await self.db.fetchone(
                "SELECT weight FROM policies WHERE situation_id=? AND account_id=?",
                (situation_id, account_id),
            )
            if not policy:
                continue
            precision = _ratio(item["cd"], item["cd"] + item["fa"])
            new_weight = policy["weight"]
            action = None
            if precision < 0.4:
                new_weight = max(0.05, policy["weight"] * 0.9)
                action = "downweight"
            elif precision >= 0.8 and item["cd"] >= 5:
                new_weight = min(1.0, policy["weight"] + 0.02)
                action = "upweight"
            if action:
                await self.db.execute(
                    "UPDATE policies SET weight=?, updated_at_ms=? WHERE situation_id=?",
                    (new_weight, now_ms(), situation_id),
                )
                await log(self.db, account_id, "system", f"eval.{action}", "policy", situation_id)
                adjustments.append(
                    {
                        "situation_id": situation_id,
                        "action": action,
                        "old_weight": round(policy["weight"], 4),
                        "new_weight": round(new_weight, 4),
                        "precision": round(precision, 4),
                        "samples": item["n"],
                    }
                )
        return adjustments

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

