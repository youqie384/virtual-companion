from __future__ import annotations

import json
import random
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from .audit import log
from .db import Database
from .evaluation import POLICY_VERSION, get_gate
from .ids import now_ms, ulid

GLOBAL_DAILY_CAP = 6
SITUATION_DAILY_CAP = 2
DEDUPE_WINDOW_MS = 30 * 60 * 1000
INTENT_TTL_MS = 10 * 60 * 1000
DRAFT_TTL_MS = 24 * 3600 * 1000
# 提前决策、延后下发：cautious 时不立即打断，10 分钟后再投递。
DEFER_CAUTIOUS_MS = 10 * 60 * 1000
SUPPORTED_DRAFT_ACTIONS = (
    "commitment.create", "todo.create", "remind.schedule",
    # 设备操作：由无障碍服务在用户确认后执行，服务端只做白名单与参数校验。
    "ui.open_app", "ui.tap_text", "ui.input_text", "ui.swipe", "ui.global", "ui.read_screen",
)
UI_GLOBAL_ACTIONS = ("back", "home", "recents", "notifications")
PACKAGE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+$")


def validate_ui_payload(action: str, payload: dict) -> str | None:
    """设备操作参数校验；返回错误原因，None 表示通过。"""
    if action == "ui.open_app":
        package = str(payload.get("package", "")).strip()
        if not PACKAGE_RE.match(package) or len(package) > 200:
            return "invalid package"
    elif action == "ui.tap_text":
        text = str(payload.get("text", "")).strip()
        if not text or len(text) > 40:
            return "invalid tap text"
    elif action == "ui.input_text":
        text = str(payload.get("text", ""))
        if not text or len(text) > 200:
            return "invalid input text"
    elif action == "ui.swipe":
        if payload.get("direction") not in ("up", "down", "left", "right"):
            return "invalid swipe direction"
    elif action == "ui.global":
        if payload.get("name") not in UI_GLOBAL_ACTIONS:
            return "invalid global action"
    return None
# 闸下探索：避免高闸值与低提案量互相锁定，形成样本饥饿。
EXPLORE_UNDER_GATE = 0.05

TONE_PREFIX = {
    "gentle": "",
    "concise": "简短说：",
    "playful": "冒个泡：",
}

CHANNEL_CAP_MAP = {
    "notification": {"notification"},
    "speech": {"speech", "speech.tts"},
    "hint": {"hint", "widget", "display.text"},
}


def _allowed_channels(caps: set[str]) -> set[str]:
    allowed = {"notification"}
    for channel, required in CHANNEL_CAP_MAP.items():
        if caps & required:
            allowed.add(channel)
    return allowed


def account_date(ts_ms: int, tz: str) -> str:
    return datetime.fromtimestamp(ts_ms / 1000, tz=ZoneInfo(tz)).strftime("%Y-%m-%d")


def _pick(priors: dict[str, float], explore_rate: float, allowed: set[str]) -> str:
    candidates = {k: v for k, v in priors.items() if k in allowed} or {"notification": 1.0}
    if random.random() < explore_rate:
        return random.choice(list(candidates))
    return max(candidates.items(), key=lambda kv: kv[1])[0]


class PolicyEngine:
    def __init__(self, db: Database):
        self.db = db

    async def _ledger_count(self, account_id: str, date: str, situation_id: str | None = None) -> int:
        if situation_id is None:
            row = await self.db.fetchone(
                "SELECT COALESCE(SUM(count),0) AS c FROM budget_ledger WHERE account_id=? AND date=?",
                (account_id, date),
            )
        else:
            row = await self.db.fetchone(
                "SELECT COUNT AS c FROM budget_ledger WHERE account_id=? AND date=? AND situation_id=?",
                (account_id, date, situation_id),
            )
        return int(row["c"]) if row else 0

    async def _consume(self, account_id: str, date: str, situation_id: str) -> None:
        await self.db.execute(
            "INSERT INTO budget_ledger(account_id, date, situation_id, count) VALUES (?,?,?,1)"
            " ON CONFLICT(account_id, date, situation_id) DO UPDATE SET count=count+1",
            (account_id, date, situation_id),
        )

    async def _recent_intent(self, account_id: str, situation_id: str, at: int) -> bool:
        row = await self.db.fetchone(
            "SELECT 1 FROM intents WHERE account_id=? AND situation_id=? AND created_at_ms>=?"
            " AND status IN ('pending','sent') LIMIT 1",
            (account_id, situation_id, at - DEDUPE_WINDOW_MS),
        )
        return row is not None

    async def compose_text(self, state: dict, situation_label: str | None, tone: str, hour: float) -> str:
        prefix = TONE_PREFIX.get(tone, "")
        if state.get("availability") == "resting":
            body = "这个点还没睡的话，我在。要不要把明天第一件事先告诉我，我替你记着？"
        elif state.get("availability") == "cautious":
            body = "感觉你现在有点满。我不打扰，只问一句：需要我帮你挡掉哪件事吗？"
        elif 5 <= hour < 11:
            body = "早。今天你最想先解决哪一件？我可以先替你把杂事收一收。"
        elif 11 <= hour < 18:
            body = "刚注意到你切了好几次应用。要不要我帮你把接下来这半小时理一下？"
        elif 18 <= hour < 23:
            body = "今天收尾前，有没有哪件事想让我替你记着？"
        else:
            body = "还在忙呀。需要我安静陪着，还是帮你收个尾？"
        if situation_label:
            body = f"「{situation_label}」的时候到了。" + body
        return prefix + body

    async def _device_caps(self, device_id: str) -> set[str]:
        rows = await self.db.fetchall("SELECT capability FROM capabilities WHERE device_id=?", (device_id,))
        caps = {row["capability"] for row in rows}
        caps.add("notification")
        return caps

    async def create_intent(
        self,
        account_id: str,
        device_id: str,
        situation_id: str,
        state: dict,
        *,
        consume_budget: bool = True,
        actor: str = "policy",
        at: int | None = None,
        skip_dedupe: bool = False,
        with_reason: bool = False,
        scheduled_at_ms: int | None = None,
    ):
        ts = at or now_ms()
        policy = await self.db.fetchone(
            "SELECT * FROM policies WHERE situation_id=? AND account_id=?", (situation_id, account_id)
        )
        if not policy:
            return (None, "no_policy") if with_reason else None
        account = await self.db.fetchone("SELECT tz FROM accounts WHERE id=?", (account_id,))
        tz = account["tz"] if account else "Asia/Shanghai"
        date = account_date(ts, tz)
        if consume_budget:
            if await self._ledger_count(account_id, date) >= GLOBAL_DAILY_CAP:
                return (None, "budget_cap") if with_reason else None
            if await self._ledger_count(account_id, date, situation_id) >= SITUATION_DAILY_CAP:
                return (None, "budget_cap") if with_reason else None
            if policy["silence_until_ms"] > ts:
                return (None, "silence_until") if with_reason else None
        if not skip_dedupe and await self._recent_intent(account_id, situation_id, ts):
            return (None, "recent_intent") if with_reason else None

        caps = await self._device_caps(device_id)
        channel = _pick(json.loads(policy["channel_prior"]), policy["explore_rate"], _allowed_channels(caps))
        tone = _pick(json.loads(policy["tone_prior"]), policy["explore_rate"],
                     {"gentle", "concise", "playful"})
        situation = await self.db.fetchone(
            "SELECT label FROM situations WHERE id=? AND account_id=?", (situation_id, account_id)
        )
        hour = datetime.fromtimestamp(ts / 1000, tz=ZoneInfo(tz)).hour
        text = await self.compose_text(state, situation["label"] if situation else None, tone, hour)
        intent_id = ulid(ts)
        dedupe_key = f"{situation_id}:{ts // DEDUPE_WINDOW_MS}"
        kind = {"speech": "SPEAK", "notification": "NOTIFY", "hint": "HINT", "widget": "HINT"}.get(
            channel, "NOTIFY"
        )
        if consume_budget:
            await self._consume(account_id, date, situation_id)
        deliver_at = scheduled_at_ms or ts
        await self.db.execute(
            "INSERT INTO intents(id, account_id, situation_id, state_id, device_id, kind, text, tone,"
            " channel, priority, expires_at_ms, dedupe_key, evidence_json, status, created_at_ms,"
            " scheduled_at_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                intent_id,
                account_id,
                situation_id,
                state.get("id"),
                device_id,
                kind,
                text,
                tone,
                channel,
                5,
                deliver_at + INTENT_TTL_MS,
                dedupe_key,
                json.dumps(state.get("evidence", []), ensure_ascii=False),
                "pending",
                ts,
                deliver_at,
            ),
        )
        await log(self.db, account_id, actor, "intent.create", "intent", intent_id)
        result = {"id": intent_id, "text": text, "kind": kind, "channel": channel, "tone": tone}
        return (result, "intent_created") if with_reason else result

    async def create_act_draft(self, account_id: str, device_id: str, action: str,
                               payload: dict, text: str, at: int | None = None) -> dict:
        """生成 ACT 草稿 Intent；不执行任何副作用，等设备确认后回调 API。"""
        if action not in SUPPORTED_DRAFT_ACTIONS:
            raise ValueError(f"unsupported draft action: {action}")
        ts = at or now_ms()
        intent_id = ulid(ts)
        await self.db.execute(
            "INSERT INTO intents(id, account_id, situation_id, state_id, device_id, kind, text, tone,"
            " channel, priority, expires_at_ms, dedupe_key, evidence_json, status, created_at_ms,"
            " scheduled_at_ms, action, action_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                intent_id, account_id, None, None, device_id, "ACT", text, "gentle",
                "notification", 6, ts + DRAFT_TTL_MS, f"draft:{intent_id}", "[]",
                "pending", ts, ts, action, json.dumps(payload, ensure_ascii=False),
            ),
        )
        await log(self.db, account_id, "system", "draft.create", "intent", intent_id)
        return {"id": intent_id, "action": action, "payload": payload, "text": text}

    async def create_reminder(self, account_id: str, device_id: str, commitment_id: str,
                              content: str, at: int | None = None) -> str:
        """用户明确要求的提醒：不走开口闸/预算，避免被策略静默。"""
        ts = at or now_ms()
        intent_id = ulid(ts)
        text = f"提醒你：{content}"
        await self.db.execute(
            "INSERT INTO intents(id, account_id, situation_id, state_id, device_id, kind, text, tone,"
            " channel, priority, expires_at_ms, dedupe_key, evidence_json, status, created_at_ms,"
            " scheduled_at_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                intent_id, account_id, None, None, device_id, "NOTIFY", text, "gentle",
                "notification", 8, ts + INTENT_TTL_MS, f"commitment:{commitment_id}", "[]",
                "pending", ts, ts,
            ),
        )
        await log(self.db, account_id, "commitment", "intent.create", "intent", intent_id)
        return intent_id

    async def _log_decision(
        self,
        account_id: str,
        ts: int,
        situation_id: str | None,
        state_id: str | None,
        device_id: str | None,
        proposed: bool,
        reason: str,
        score: float,
        availability: str | None,
        intent_id: str | None = None,
        gate: float = 0.0,
        weight: float = 0.0,
    ) -> None:
        await self.db.execute(
            "INSERT INTO policy_decisions(id, account_id, ts_ms, situation_id, state_id, device_id,"
            " proposed, reason, score, availability, intent_id, policy_version, gate, weight)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                ulid(ts), account_id, ts, situation_id, state_id, device_id,
                1 if proposed else 0, reason, round(score, 4), availability, intent_id,
                POLICY_VERSION, round(gate, 4), round(weight, 4),
            ),
        )

    async def decide(self, account_id: str, device_id: str, situation_id: str, state: dict) -> dict | None:
        """ProactiveAgent 口径的开口决策：留下提案或静默的理由，供评测回路归因。"""
        ts = now_ms()
        availability = state.get("availability")
        policy = await self.db.fetchone(
            "SELECT * FROM policies WHERE situation_id=? AND account_id=?", (situation_id, account_id)
        )
        if not policy:
            await self._log_decision(account_id, ts, situation_id, state.get("id"), device_id,
                                     False, "no_policy", 0.0, availability)
            return None
        weight = policy["weight"]
        signals_used = state.get("signals_used") or []
        if signals_used:
            placeholders = ",".join("?" for _ in signals_used)
            sig_rows = await self.db.fetchall(
                f"SELECT weight FROM signal_weights WHERE account_id=? AND status='active'"
                f" AND signal_id IN ({placeholders})",
                (account_id, *signals_used),
            )
            signal_bonus = min(0.4, sum(float(r["weight"]) for r in sig_rows))
            weight = min(1.0, weight + signal_bonus)
        if availability == "resting":
            weight *= 0.3
        elif availability == "cautious":
            weight *= 0.6
        score = max(0.0, min(1.0, weight))
        if policy["silence_until_ms"] > ts:
            await self._log_decision(account_id, ts, situation_id, state.get("id"), device_id,
                                     False, "silence_until", score, availability, gate=0.0, weight=weight)
            return None
        gate = await get_gate(self.db, account_id)
        explored = False
        if score < gate:
            explored = random.random() < EXPLORE_UNDER_GATE
            if not explored:
                await self._log_decision(account_id, ts, situation_id, state.get("id"), device_id,
                                         False, "below_gate", score, availability, gate=gate, weight=weight)
                return None
        if not explored and random.random() > score:
            await self._log_decision(account_id, ts, situation_id, state.get("id"), device_id,
                                     False, "probability_gate", score, availability, gate=gate, weight=weight)
            return None
        intent, reason = await self.create_intent(
            account_id, device_id, situation_id, state, with_reason=True, at=ts,
            scheduled_at_ms=ts + DEFER_CAUTIOUS_MS if availability == "cautious" else ts,
        )
        if intent is not None and explored:
            reason = "explore_under_gate"
        await self._log_decision(
            account_id, ts, situation_id, state.get("id"), device_id,
            intent is not None, reason, score, availability,
            intent["id"] if intent else None, gate=gate, weight=weight,
        )
        return intent

    async def budget(self, account_id: str) -> dict:
        account = await self.db.fetchone("SELECT tz FROM accounts WHERE id=?", (account_id,))
        tz = account["tz"] if account else "Asia/Shanghai"
        date = account_date(now_ms(), tz)
        return {
            "date": date,
            "tz": tz,
            "global_used": await self._ledger_count(account_id, date),
            "global_cap": GLOBAL_DAILY_CAP,
            "situations": [
                {
                    "situation_id": row["situation_id"],
                    "count": row["count"],
                    "cap": SITUATION_DAILY_CAP,
                }
                for row in await self.db.fetchall(
                    "SELECT situation_id, count FROM budget_ledger WHERE account_id=? AND date=? AND situation_id<>''",
                    (account_id, date),
                )
            ],
        }
