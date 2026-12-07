from __future__ import annotations

import base64
import json
import os
import secrets
import time
from dataclasses import dataclass, field

from .db import Database, hash_secret
from .ids import now_ms, ulid

CODE_TTL_MS = 5 * 60 * 1000
USER_SESSION_TTL_MS = 7 * 86400 * 1000


@dataclass
class PairingSession:
    id: str
    token: str
    code: str
    account_id: str
    expires_at_ms: int


async def ensure_dev_account(db: Database, tz: str) -> str:
    row = await db.fetchone("SELECT id FROM accounts ORDER BY created_at_ms LIMIT 1")
    if row:
        return row["id"]
    account_id = "acc_dev"
    await db.execute(
        "INSERT INTO accounts(id, created_at_ms, status, tz, hmac_key) VALUES (?,?,?,?,?)",
        (account_id, now_ms(), "active", tz, os.urandom(32)),
    )
    return account_id


async def create_session(db: Database, account_id: str) -> PairingSession:
    token = secrets.token_urlsafe(24)
    code = "".join(secrets.choice("0123456789") for _ in range(6))
    sid = ulid()
    exp = now_ms() + CODE_TTL_MS
    await db.execute(
        "INSERT INTO pairing_sessions(id, token_hash, code_hash, account_id, created_at_ms, expires_at_ms)"
        " VALUES (?,?,?,?,?,?)",
        (sid, hash_secret(token), hash_secret(code), account_id, now_ms(), exp),
    )
    return PairingSession(sid, token, code, account_id, exp)


async def claim(db: Database, token: str, device_id: str, form_factor: str, fw: str) -> dict | None:
    row = await db.fetchone(
        "SELECT * FROM pairing_sessions WHERE token_hash=? AND used=0 AND confirmed=0"
        " AND device_id IS NULL ORDER BY created_at_ms DESC LIMIT 1",
        (hash_secret(token),),
    )
    if not row or row["expires_at_ms"] < now_ms():
        return None
    poll_token = secrets.token_urlsafe(24)
    credential = secrets.token_urlsafe(32)
    updated = await db.execute(
        "UPDATE pairing_sessions SET device_id=?, form_factor=?, fw=?, poll_token_hash=?, credential_plain=?"
        " WHERE id=? AND device_id IS NULL AND confirmed=0 AND used=0",
        (device_id, form_factor, fw, hash_secret(poll_token), credential, row["id"]),
    )
    if updated != 1:
        return None
    return {"device_id": device_id, "poll_token": poll_token, "status": "pending"}


async def confirm(db: Database, sid_or_code: str, account_id: str) -> bool:
    hashed = hash_secret(sid_or_code)
    row = await db.fetchone(
        "SELECT * FROM pairing_sessions WHERE (id=? OR token_hash=? OR code_hash=?) AND account_id=?"
        " ORDER BY created_at_ms DESC LIMIT 1",
        (sid_or_code, hashed, hashed, account_id),
    )
    if not row or row["used"] or row["expires_at_ms"] < now_ms():
        return False
    user_token = row["user_token_plain"] or secrets.token_urlsafe(32)
    await db.execute(
        "UPDATE pairing_sessions SET confirmed=1, user_token_plain=? WHERE id=?",
        (user_token, row["id"]),
    )
    return True


async def poll(db: Database, poll_token: str, settings_public_host: str, mqtt_port: int) -> dict | None:
    row = await db.fetchone(
        "SELECT * FROM pairing_sessions WHERE poll_token_hash=? LIMIT 1",
        (hash_secret(poll_token),),
    )
    if not row:
        return None
    if row["expires_at_ms"] < now_ms():
        return {"status": "expired"}
    if not row["confirmed"]:
        return {"status": "pending"}
    if row["used"] or not row["credential_plain"]:
        return {"status": "expired"}
    device_id = row["device_id"]
    account = await db.fetchone("SELECT hmac_key FROM accounts WHERE id=?", (row["account_id"],))
    credential = row["credential_plain"]
    user_token = row["user_token_plain"]
    await db.execute(
        "INSERT OR REPLACE INTO device_credentials(device_id, account_id, credential_hash, issued_at_ms)"
        " VALUES (?,?,?,?)",
        (device_id, row["account_id"], hash_secret(credential), now_ms()),
    )
    if user_token:
        await db.execute(
            "INSERT INTO user_sessions(id, account_id, token_hash, created_at_ms, expires_at_ms, source)"
            " VALUES (?,?,?,?,?,'pairing')",
            (ulid(), row["account_id"], hash_secret(user_token), now_ms(),
             now_ms() + USER_SESSION_TTL_MS),
        )
    await db.execute(
        "UPDATE pairing_sessions SET used=1, credential_plain=NULL, user_token_plain=NULL WHERE id=?",
        (row["id"],),
    )
    return {
        "status": "paired",
        "account_id": row["account_id"],
        "device_id": device_id,
        "credential": credential,
        "user_token": user_token,
        "hmac_key_b64": base64.b64encode(account["hmac_key"]).decode("ascii"),
        "mqtt_host": settings_public_host,
        "mqtt_port": mqtt_port,
    }


async def verify_device_token(db: Database, credential: str) -> dict | None:
    row = await db.fetchone(
        "SELECT c.*, a.tz, a.status FROM device_credentials c JOIN accounts a ON a.id=c.account_id"
        " WHERE c.credential_hash=? AND c.revoked_at_ms IS NULL",
        (hash_secret(credential),),
    )
    if not row or row["status"] != "active":
        return None
    return {"account_id": row["account_id"], "device_id": row["device_id"], "tz": row["tz"]}


async def verify_user_token(db: Database, token: str) -> dict | None:
    row = await db.fetchone(
        "SELECT s.account_id, s.expires_at_ms, a.status, a.tz FROM user_sessions s"
        " JOIN accounts a ON a.id=s.account_id"
        " WHERE s.token_hash=? AND s.revoked_at_ms IS NULL",
        (hash_secret(token),),
    )
    if not row or row["status"] != "active" or row["expires_at_ms"] <= now_ms():
        return None
    return {"account_id": row["account_id"], "tz": row["tz"]}


def parse_code(token_or_code: str) -> str:
    return token_or_code.strip()
