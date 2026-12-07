from __future__ import annotations

import asyncio
import contextlib
import json
import logging

from . import pairing
from .bus import MqttBus
from .commitments import Commitments
from .config import Settings
from .db import Database
from .dialogue import Dialogue
from .discovery import active_signals, run as run_discovery
from .drafts import Drafts
from .evaluation import EvaluationEngine
from .features import FeatureRegistry, Window
from .ids import now_ms
from .ingest import Ingest
from .learning import Learning
from .memory import MemoryStore
from .metrics import prediction_lead
from .outbox import Outbox
from .policy import PolicyEngine
from .registry import Registry
from .routing import Routing
from .situation import SituationEngine
from .world_model import WorldModel

log = logging.getLogger("mind.runtime")


class Runtime:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.db = Database(settings.db_path)
        self.bus = MqttBus(settings, self._on_upstream, self._on_presence)
        self.registry = Registry(self.db)
        self._features: dict[str, FeatureRegistry] = {}
        self.world = WorldModel(self.db, self.features_for, settings)
        self.situations = SituationEngine(self.db)
        self.policy = PolicyEngine(self.db)
        self.routing = Routing(self.db)
        self.outbox = Outbox(self.db, self.bus)
        self.learning = Learning(self.db)
        self.dialogue = Dialogue(self.db, settings)
        self.memory = MemoryStore(self.db, settings)
        self.commitments = Commitments(self.db)
        self.drafts = Drafts(self.db)
        self.evaluation = EvaluationEngine(self.db)
        self.ingest = Ingest(
            self.db, self.bus, self.registry, settings, self.after_events, self._after_feedback
        )
        self.account_id = "acc_dev"
        self._tasks: list[asyncio.Task] = []
        self._stopping = False

    def features_for(self, account_id: str) -> FeatureRegistry:
        registry = self._features.get(account_id)
        if registry is None:
            registry = FeatureRegistry()
            self._features[account_id] = registry
        return registry

    @property
    def features(self) -> FeatureRegistry:
        return self.features_for(self.account_id)

    async def start(self) -> None:
        await self.db.init()
        self.account_id = await pairing.ensure_dev_account(self.db, self.settings.tz)
        accounts = await self.db.fetchall("SELECT id FROM accounts WHERE status='active'")
        for row in accounts:
            acc_id = row["id"]
            rows = await self.db.fetchall(
                "SELECT signal_id, signature_json FROM signal_weights WHERE account_id=? AND status='active'",
                (acc_id,),
            )
            self.features_for(acc_id).load_discovered(rows)
            await self.situations.ensure_default(acc_id, self.features_for(acc_id).version)
        await self.memory.backfill_embeddings()
        await self.memory.ensure_indexes()
        self.bus.start(asyncio.get_running_loop())
        self._tasks = [
            asyncio.create_task(self._outbox_loop()),
            asyncio.create_task(self._policy_loop()),
            asyncio.create_task(self._maintenance_loop()),
            asyncio.create_task(self._discovery_loop()),
            asyncio.create_task(self._commitment_loop()),
        ]
        log.info("mind runtime started account=%s db=%s", self.account_id, self.settings.db_path)

    async def stop(self) -> None:
        self._stopping = True
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self.bus.stop()
        await self.db.close()

    async def _after_feedback(self, account_id: str) -> None:
        """Feedback 之后按 ProactiveAgent 口径重算评测，并自适应调整开口闸值。"""
        try:
            await self.evaluation.maybe_run(account_id)
        except Exception:
            log.exception("evaluation after feedback failed")

    async def run_evaluation_now(self) -> dict:
        return await self.evaluation.run(self.account_id)

    async def _on_upstream(self, account_id: str, device_id: str, payload: bytes) -> None:
        await self.ingest.handle(account_id, device_id, payload)

    async def _on_presence(self, account_id: str, device_id: str, state: str) -> None:
        await self.registry.set_presence(account_id, device_id, state)
        log.info("presence %s %s", device_id, state)

    async def _active_signals(self, account_id: str) -> list[dict]:
        rows = await self.db.fetchall(
            "SELECT signal_id, signature_json, weight FROM signal_weights"
            " WHERE account_id=? AND status='active'",
            (account_id,),
        )
        return [
            {
                "signal_id": row["signal_id"],
                "signature": json.loads(row["signature_json"]),
                "weight": row["weight"],
            }
            for row in rows
        ]

    async def after_events(self, account_id: str, types: list[str], realtime: bool = True,
                           backfill_ts: int = 0) -> None:
        """实时路径：关键事件立即重算并评估；回补只重算历史状态段，绝不主动表达。"""
        if not realtime:
            if backfill_ts:
                near = await self.db.fetchone(
                    "SELECT 1 FROM states WHERE account_id=? AND ts_ms BETWEEN ? AND ? LIMIT 1",
                    (account_id, backfill_ts - 5 * 60 * 1000, backfill_ts + 5 * 60 * 1000),
                )
                if not near:
                    await self.world.compute(account_id, at_ms=backfill_ts, force=True)
            return
        signals = await self._active_signals(account_id)
        key = any(
            signal["weight"] >= 0.15 and any(t in types for t in signal["signature"])
            for signal in signals
        )
        state = await self.world.compute(account_id, force=key)
        if not state:
            return
        if key:
            situation_id = await self.situations.assign(account_id, state)
            await self._decide(account_id, situation_id, state)

    async def _decide(self, account_id: str, situation_id: str, state: dict) -> None:
        device_id = await self.routing.pick(account_id, situation_id)
        if not device_id:
            return
        await self.policy.decide(account_id, device_id, situation_id, state)

    async def _outbox_loop(self) -> None:
        while not self._stopping:
            try:
                await self.outbox.tick()
            except Exception:
                log.exception("outbox tick failed")
            await asyncio.sleep(self.settings.outbox_interval_s)

    async def _policy_loop(self) -> None:
        while not self._stopping:
            await asyncio.sleep(self.settings.policy_interval_s)
            try:
                await self.run_policy_once()
            except Exception:
                log.exception("policy tick failed")

    async def _commitment_loop(self) -> None:
        while not self._stopping:
            try:
                await self.run_due_commitments()
            except Exception:
                log.exception("commitment tick failed")
            await asyncio.sleep(60)

    async def run_due_commitments(self) -> int:
        """到期承诺转为提醒 Intent；只在下发成功后标记，避免离线丢提醒或重复发送。"""
        now = now_ms()
        sent = 0
        accounts = await self.db.fetchall("SELECT id FROM accounts WHERE status='active'")
        for row in accounts:
            account_id = row["id"]
            for item in await self.commitments.due(account_id, now):
                device_id = await self.routing.pick(account_id, None)
                if not device_id:
                    break
                intent_id = await self.policy.create_reminder(
                    account_id, device_id, item["id"], item["content"], at=now
                )
                await self.commitments.mark_notified(account_id, item["id"], intent_id, now)
                sent += 1
        if sent:
            log.info("commitment reminders queued: %s", sent)
        return sent

    async def run_policy_once(self) -> int:
        accounts = await self.db.fetchall("SELECT id FROM accounts WHERE status='active'")
        created = 0
        for row in accounts:
            account_id = row["id"]
            devices = await self.registry.online_devices(account_id)
            if not devices:
                continue
            state = await self.world.compute(account_id)
            if not state:
                continue
            situation_id = await self.situations.assign(account_id, state)
            device_id = await self.routing.pick(account_id, situation_id)
            if not device_id:
                continue
            intent = await self.policy.decide(account_id, device_id, situation_id, state)
            if intent:
                created += 1
        return created

    async def for_account(self, account_id: str):
        return account_id

    async def force_intent(self, account_id: str) -> dict | None:
        state = await self.world.compute(account_id, force=True)
        if not state:
            return None
        situation_id = await self.situations.assign(account_id, state)
        device_id = await self.routing.pick(account_id, situation_id)
        if not device_id:
            devices = await self.db.fetchall(
                "SELECT id FROM devices WHERE account_id=? ORDER BY created_at_ms DESC LIMIT 1", (account_id,)
            )
            if not devices:
                return None
            device_id = devices[0]["id"]
        return await self.policy.create_intent(
            account_id, device_id, situation_id, state,
            consume_budget=False, actor="dev", skip_dedupe=True,
        )

    async def _maintenance_loop(self) -> None:
        while not self._stopping:
            try:
                now = now_ms()
                await self.db.execute("DELETE FROM dedupe WHERE expire_ms<?", (now,))
                await self.db.execute(
                    "DELETE FROM events WHERE ts_ms<?", (now - 180 * 86400 * 1000,)
                )
                await self.db.execute(
                    "DELETE FROM policy_decisions WHERE ts_ms<?", (now - 30 * 86400 * 1000,)
                )
                # D3：评测快照保留 180 天，与 policy_decisions 的 30 天分开。
                await self.db.execute(
                    "DELETE FROM evaluation_runs WHERE ts_ms<?", (now - 180 * 86400 * 1000,)
                )
                await self.db.execute(
                    "DELETE FROM evaluation_consumed WHERE evaluated_at_ms<?",
                    (now - 180 * 86400 * 1000,),
                )
                await self.db.execute(
                    "DELETE FROM user_sessions WHERE expires_at_ms<?", (now - 30 * 86400 * 1000,)
                )
                await self.db.execute(
                    "DELETE FROM pairing_sessions WHERE expires_at_ms<?", (now - 7 * 86400 * 1000,)
                )
                await self.db.execute(
                    "DELETE FROM event_payload_cache WHERE expire_ms<?", (now,)
                )
                await self.memory.purge()
                await self.memory.forget_faded(now)
                await self.memory.purge_expired_accounts(now)
            except Exception:
                log.exception("maintenance failed")
            await asyncio.sleep(3600)

    async def _discovery_loop(self) -> None:
        while not self._stopping:
            try:
                await self.run_daily_discovery_if_due()
            except Exception:
                log.exception("discovery failed")
            await asyncio.sleep(600)

    async def run_daily_discovery_if_due(self) -> list[dict]:
        from datetime import datetime
        from zoneinfo import ZoneInfo

        now = now_ms()
        accounts = await self.db.fetchall("SELECT id, tz FROM accounts WHERE status='active'")
        all_results: list[dict] = []
        any_ran = False
        for account in accounts:
            acc_id = account["id"]
            local = datetime.fromtimestamp(now / 1000, tz=ZoneInfo(account["tz"] or self.settings.tz))
            if local.hour < 3:
                continue
            key = f"discovery_last:{acc_id}"
            row = await self.db.fetchone("SELECT v FROM kv WHERE k=?", (key,))
            today = local.strftime("%Y-%m-%d")
            if row and row["v"] == today:
                continue
            any_ran = True
            results = await self.run_discovery_now(acc_id)
            await self.evaluation.run(acc_id)
            await self.db.execute(
                "INSERT INTO kv(k,v) VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                (key, today),
            )
            all_results.extend(results)
        if any_ran:
            try:
                await self.memory.consolidate_all(now)
            except Exception:
                log.exception("memory consolidation failed")
        return all_results

    async def run_discovery_now(self, account_id: str | None = None) -> list[dict]:
        acc_id = account_id or self.account_id
        results = await run_discovery(self.db, acc_id, registry=self.features_for(acc_id), at_ms=now_ms())
        return results

    async def status(self, account_id: str) -> dict:
        devices = await self.db.fetchall(
            "SELECT d.id, d.form_factor, d.fw, d.last_seen_ms, d.clock_confident,"
            " COALESCE(p.state,'offline') AS presence,"
            " (SELECT COUNT(*) FROM capabilities c WHERE c.device_id=d.id) AS caps"
            " FROM devices d LEFT JOIN presence p ON p.device_id=d.id WHERE d.account_id=?"
            " ORDER BY d.created_at_ms",
            (account_id,),
        )
        state = await self.world.latest_state(account_id)
        return {
            "account_id": account_id,
            "devices": [dict(row) for row in devices],
            "state": state,
            "budget": await self.policy.budget(account_id),
            "situations": await self.situations.list(account_id),
            "features_version": self.features_for(account_id).version,
            "signal_count": len(await active_signals(self.db, account_id)),
            "mqtt_connected": self.bus.connected,
            "evaluation": await self.evaluation.latest(account_id),
            "prediction_lead": await prediction_lead(self.db, account_id),
        }
