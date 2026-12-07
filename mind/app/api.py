from __future__ import annotations

import asyncio
import base64
import hmac
import json

from fastapi import Depends, FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from . import pairing
from .audit import log
from .db import hash_secret
from .discovery import active_signals
from .ids import now_ms
from .metrics import prediction_lead
from .policy import SUPPORTED_DRAFT_ACTIONS, validate_ui_payload
from .runtime import Runtime


class PairingCreate(BaseModel):
    pass


class PairingClaim(BaseModel):
    token: str
    device_id: str
    form_factor: str = "phone"
    fw: str = ""


class ConfirmBody(BaseModel):
    session_id: str


class ChatBody(BaseModel):
    text: str


class RenameBody(BaseModel):
    label: str


class MergeBody(BaseModel):
    keep_id: str
    merge_id: str


class OnboardingBody(BaseModel):
    answers: dict[str, str]


class DraftConfirmBody(BaseModel):
    action: str
    payload: dict
    intent_id: str | None = None
    auto: bool = False


def create_app(runtime: Runtime) -> FastAPI:
    app = FastAPI(title="Virtual Companion Mind", version="port.v1")
    app.state.runtime = runtime
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(runtime.settings.cors_origins),
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
        allow_credentials=False,
    )

    async def _account_active(account_id: str) -> bool:
        row = await runtime.db.fetchone("SELECT status FROM accounts WHERE id=?", (account_id,))
        return bool(row and row["status"] == "active")

    async def identity(authorization: str | None = Header(default=None)) -> dict:
        if not authorization or not authorization.lower().startswith("bearer "):
            raise HTTPException(401, "missing bearer token")
        token = authorization.split(" ", 1)[1].strip()
        if runtime.settings.dev_token and hmac.compare_digest(token, runtime.settings.dev_token):
            if not await _account_active(runtime.account_id):
                raise HTTPException(403, "account inactive")
            return {"account_id": runtime.account_id, "actor": "user", "device_id": None}
        user = await pairing.verify_user_token(runtime.db, token)
        if user:
            return {"account_id": user["account_id"], "actor": "user", "device_id": None}
        info = await pairing.verify_device_token(runtime.db, token)
        if not info:
            raise HTTPException(401, "invalid token")
        return {"account_id": info["account_id"], "actor": "device", "device_id": info["device_id"]}

    async def require_user(ident: dict = Depends(identity)) -> dict:
        if ident["actor"] != "user":
            raise HTTPException(403, "user session required")
        return ident

    @app.get("/api/health")
    async def health():
        return {"ok": True, "schema_version": 1, "protocol": "port.v1", "mqtt": runtime.bus.connected}

    @app.post("/api/v1/pairing/session")
    async def create_pairing(ident: dict = Depends(require_user)):
        session = await pairing.create_session(runtime.db, ident["account_id"])
        await log(runtime.db, ident["account_id"], "user", "pairing.create", "pairing", session.id)
        return {
            "session_id": session.id,
            "token": session.token,
            "code": session.code,
            "expires_at_ms": session.expires_at_ms,
            "api_base": f"http://{runtime.settings.public_host}:{runtime.settings.api_port}",
        }

    @app.post("/api/v1/pairing/confirm")
    async def confirm_pairing(body: ConfirmBody, ident: dict = Depends(require_user)):
        ok = await pairing.confirm(runtime.db, body.session_id, ident["account_id"])
        if not ok:
            raise HTTPException(404, "session not found or expired")
        await log(runtime.db, ident["account_id"], "user", "pairing.confirm", "pairing", body.session_id)
        return {"confirmed": True}

    @app.post("/api/v1/pairing/claim")
    async def claim_pairing(body: PairingClaim):
        result = await pairing.claim(runtime.db, body.token, body.device_id, body.form_factor, body.fw)
        if not result:
            raise HTTPException(404, "invalid or expired pairing token")
        return result

    @app.get("/api/v1/pairing/poll/{poll_token}")
    async def poll_pairing(poll_token: str):
        result = await pairing.poll(
            runtime.db, poll_token, runtime.settings.public_host, runtime.settings.mqtt_port
        )
        if result is None:
            raise HTTPException(404, "unknown poll token")
        return result

    @app.post("/api/v1/chat")
    async def chat(body: ChatBody, ident: dict = Depends(identity)):
        if not body.text.strip():
            raise HTTPException(400, "empty text")
        return await runtime.dialogue.reply(ident["account_id"], body.text.strip())

    @app.get("/api/v1/chat/history")
    async def chat_history(ident: dict = Depends(identity)):
        return {"messages": await runtime.dialogue.history(ident["account_id"])}

    @app.websocket("/api/v1/chat/ws")
    async def chat_ws(websocket: WebSocket):
        auth_header = websocket.headers.get("authorization", "")
        token = ""
        if auth_header.lower().startswith("bearer "):
            token = auth_header.split(" ", 1)[1].strip()
        if not token:
            token = websocket.query_params.get("token", "").strip()
        account_id: str | None = None
        if token and runtime.settings.dev_token and hmac.compare_digest(token, runtime.settings.dev_token):
            if await _account_active(runtime.account_id):
                account_id = runtime.account_id
        elif token:
            user = await pairing.verify_user_token(runtime.db, token)
            if user:
                account_id = user["account_id"]
            else:
                info = await pairing.verify_device_token(runtime.db, token)
                if info:
                    account_id = info["account_id"]
        if not account_id:
            await websocket.close(code=4401)
            return
        await websocket.accept()
        try:
            while True:
                try:
                    payload = await asyncio.wait_for(websocket.receive_json(), timeout=300)
                except asyncio.TimeoutError:
                    await websocket.close(code=1000)
                    return
                text = str(payload.get("text", "")).strip()
                if not text:
                    continue
                result = await runtime.dialogue.reply(account_id, text)
                await websocket.send_json({"type": "reply", **result})
        except WebSocketDisconnect:
            return

    @app.get("/api/v1/status")
    async def status(ident: dict = Depends(identity)):
        return await runtime.status(ident["account_id"])

    @app.get("/api/v1/evaluation")
    async def evaluation(ident: dict = Depends(identity)):
        account_id = ident["account_id"]
        latest = await runtime.evaluation.latest(account_id)
        return {
            **latest,
            "history": await runtime.evaluation.history(account_id, 10),
        }

    @app.get("/api/v1/metrics")
    async def metrics(ident: dict = Depends(identity)):
        return await prediction_lead(runtime.db, ident["account_id"])

    @app.post("/api/v1/evaluation/rollback")
    async def evaluation_rollback(ident: dict = Depends(require_user)):
        """闸值回滚入口：把自适应闸值恢复到默认值，并持久化。"""
        gate = await runtime.evaluation.reset_gate(ident["account_id"])
        return {"gate": gate, "reset": True}

    @app.get("/api/v1/budget")
    async def budget(ident: dict = Depends(identity)):
        return await runtime.policy.budget(ident["account_id"])

    @app.get("/api/v1/discovery")
    async def discovery_page(ident: dict = Depends(identity)):
        account_id = ident["account_id"]
        signals = await active_signals(runtime.db, account_id)
        candidates = await runtime.db.fetchall(
            "SELECT id, signature_json, target, support, exposure, lift, status, updated_at_ms"
            " FROM signal_candidates WHERE account_id=? ORDER BY updated_at_ms DESC LIMIT 50",
            (account_id,),
        )
        policies = await runtime.db.fetchall(
            "SELECT p.situation_id, p.weight, p.channel_prior, p.tone_prior, p.ignore_streak,"
            " p.silence_until_ms, s.label, s.sample_count, s.weight AS situation_weight"
            " FROM policies p JOIN situations s ON s.id=p.situation_id AND s.account_id=p.account_id"
            " WHERE p.account_id=?"
            " ORDER BY s.sample_count DESC",
            (account_id,),
        )
        return {
            "note": "这是我们共同的学习结果，只读透明窗，不是确认门。",
            "signals": signals,
            "candidates": [
                {
                    "id": row["id"],
                    "signature": json.loads(row["signature_json"]),
                    "target": row["target"],
                    "support": row["support"],
                    "exposure": row["exposure"],
                    "lift": round(row["lift"], 3),
                    "status": row["status"],
                    "updated_at_ms": row["updated_at_ms"],
                }
                for row in candidates
            ],
            "policies": [
                {
                    "situation_id": row["situation_id"],
                    "label": row["label"],
                    "weight": round(row["weight"], 3),
                    "situation_weight": round(row["situation_weight"], 3),
                    "channel_prior": json.loads(row["channel_prior"]),
                    "tone_prior": json.loads(row["tone_prior"]),
                    "ignore_streak": row["ignore_streak"],
                    "silence_until_ms": row["silence_until_ms"],
                    "sample_count": row["sample_count"],
                }
                for row in policies
            ],
        }

    @app.get("/api/v1/situations")
    async def situations(ident: dict = Depends(identity)):
        return {"situations": await runtime.situations.list(ident["account_id"])}

    @app.post("/api/v1/situations/{situation_id}/rename")
    async def rename_situation(situation_id: str, body: RenameBody, ident: dict = Depends(require_user)):
        await runtime.situations.rename(ident["account_id"], situation_id, body.label[:40])
        return {"ok": True}

    @app.post("/api/v1/situations/merge")
    async def merge_situations(body: MergeBody, ident: dict = Depends(require_user)):
        await runtime.situations.merge(ident["account_id"], body.keep_id, body.merge_id)
        await log(runtime.db, ident["account_id"], ident["actor"], "situation.merge", "situation", body.keep_id)
        return {"ok": True}

    @app.delete("/api/v1/situations/{situation_id}")
    async def delete_situation(situation_id: str, ident: dict = Depends(require_user)):
        if not await runtime.situations.delete(ident["account_id"], situation_id):
            raise HTTPException(400, "cannot delete situation")
        await log(runtime.db, ident["account_id"], ident["actor"], "situation.delete", "situation", situation_id)
        return {"ok": True}

    @app.get("/api/v1/memory")
    async def memories(ident: dict = Depends(identity)):
        return {"memories": await runtime.memory.list(ident["account_id"])}

    @app.get("/api/v1/commitments")
    async def commitments(ident: dict = Depends(identity)):
        return {"commitments": await runtime.commitments.list(ident["account_id"])}

    @app.post("/api/v1/commitments/{commitment_id}/complete")
    async def complete_commitment(commitment_id: str, ident: dict = Depends(require_user)):
        if not await runtime.commitments.complete(ident["account_id"], commitment_id):
            raise HTTPException(404, "commitment not found")
        return {"ok": True}

    @app.get("/api/v1/drafts")
    async def drafts(ident: dict = Depends(identity)):
        return {"drafts": await runtime.drafts.list(ident["account_id"])}

    @app.post("/api/v1/drafts/confirm")
    async def confirm_draft(body: DraftConfirmBody, ident: dict = Depends(require_user)):
        """ACT 草稿确认：用户会话校验后执行白名单动作，设备凭据不可调用。"""
        account_id = ident["account_id"]
        if not body.intent_id:
            raise HTTPException(400, "intent_id required")
        draft = await runtime.drafts.get(account_id, body.intent_id)
        if not draft:
            raise HTTPException(404, "draft not found or expired")
        if draft["action"] != body.action:
            raise HTTPException(400, "draft action mismatch")
        # 以服务端保存的草稿参数为准，避免客户端篡改。
        action = draft["action"]
        payload = draft["payload"]
        if action not in SUPPORTED_DRAFT_ACTIONS:
            raise HTTPException(400, "unsupported draft action")
        if action.startswith("ui."):
            error = validate_ui_payload(action, payload)
            if error:
                raise HTTPException(400, error)
            if body.intent_id:
                await runtime.drafts.mark(account_id, body.intent_id, "acked")
            await log(runtime.db, account_id, ident["actor"],
                      "draft.auto_confirm" if body.auto else "draft.confirm", "ui",
                      body.intent_id or action)
            # 设备拿到执行参数后由无障碍服务执行；服务端不落承诺。
            return {"ok": True, "execute": {"action": action, "payload": payload}}
        if body.auto:
            raise HTTPException(400, "auto confirm is only allowed for ui actions")
        content = str(payload.get("content", "")).strip()[:500]
        if not content:
            raise HTTPException(400, "empty draft content")
        due_raw = payload.get("due_at_ms")
        due_at_ms = int(due_raw) if isinstance(due_raw, (int, float)) else None
        existing = await runtime.db.fetchone(
            "SELECT id FROM commitments WHERE account_id=? AND content=? AND status='open'",
            (account_id, content),
        )
        if existing:
            if body.intent_id:
                await runtime.drafts.mark(account_id, body.intent_id, "acked")
            return {"ok": True, "commitment_id": existing["id"], "deduplicated": True}
        commitment_id = await runtime.commitments.create(
            account_id, content, due_at_ms, source=f"act_draft:{action}"
        )
        await runtime.memory.add(
            account_id, f"提醒：{content}", kind="commitment", commitment_id=commitment_id
        )
        if body.intent_id:
            await runtime.drafts.mark(account_id, body.intent_id, "acked")
        await log(runtime.db, account_id, ident["actor"], "draft.confirm", "commitment", commitment_id)
        return {"ok": True, "commitment_id": commitment_id}

    @app.post("/api/v1/drafts/{intent_id}/cancel")
    async def cancel_draft(intent_id: str, ident: dict = Depends(require_user)):
        if not await runtime.drafts.mark(ident["account_id"], intent_id, "cancelled"):
            raise HTTPException(404, "draft not found")
        await log(runtime.db, ident["account_id"], ident["actor"], "draft.cancel", "intent", intent_id)
        return {"ok": True}

    @app.delete("/api/v1/memory/{memory_id}")
    async def delete_memory(memory_id: str, ident: dict = Depends(require_user)):
        if not await runtime.memory.delete(ident["account_id"], memory_id):
            raise HTTPException(404, "memory not found")
        return {"ok": True}

    @app.post("/api/v1/onboarding")
    async def onboarding(body: OnboardingBody, ident: dict = Depends(require_user)):
        account_id = ident["account_id"]
        answers = {key[:64]: value[:500] for key, value in body.answers.items()}
        persona = {
            "name": answers.get("name", ""),
            "persona": answers.get("persona", "gentle"),
            "boundaries": answers.get("boundaries", ""),
        }
        style = {"tone": answers.get("tone", "gentle"), "rhythm": answers.get("rhythm", "concise")}
        await runtime.db.execute(
            "INSERT INTO trait_profiles(account_id, persona_json, style_json, updated_at_ms) VALUES (?,?,?,?)"
            " ON CONFLICT(account_id) DO UPDATE SET persona_json=excluded.persona_json,"
            " style_json=excluded.style_json, updated_at_ms=excluded.updated_at_ms",
            (account_id, json.dumps(persona, ensure_ascii=False), json.dumps(style, ensure_ascii=False), now_ms()),
        )
        for key, value in answers.items():
            if not value:
                continue
            await runtime.db.execute(
                "INSERT OR REPLACE INTO preference_seeds(account_id, key, value, source, created_at_ms)"
                " VALUES (?,?,?,?,?)",
                (account_id, key, value, "onboarding", now_ms()),
            )
        if answers.get("name"):
            await runtime.memory.add(
                account_id, f"希望被叫作「{answers['name']}」", layer="long", importance=0.9
            )
        if answers.get("goals"):
            await runtime.memory.add(
                account_id, f"最近在意的事：{answers['goals']}", layer="long", importance=0.8
            )
        await log(runtime.db, account_id, ident["actor"], "trait.onboarding", "trait_profile", account_id)
        return {"ok": True}

    @app.post("/api/v1/account/delete")
    async def delete_account(ident: dict = Depends(require_user)):
        await runtime.memory.soft_delete_account(ident["account_id"])
        return {"ok": True, "note": "30 天冷静期后物理删除；备份轮换 ≤35 天"}

    @app.get("/api/v1/account/hmac")
    async def account_hmac(ident: dict = Depends(require_user)):
        row = await runtime.db.fetchone("SELECT hmac_key FROM accounts WHERE id=?", (ident["account_id"],))
        return {"hmac_key_b64": base64.b64encode(row["hmac_key"]).decode("ascii")}

    return app
