#!/usr/bin/env python3
"""写入一组评测演示数据（开发/截图用）：8 个提案、8 次静默、3 个未被接住的需求。"""
from __future__ import annotations

import argparse
import sqlite3
import time
import uuid
from pathlib import Path

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def ulid(ts_ms: int) -> str:
    value = ts_ms
    head = []
    for _ in range(10):
        head.append(ALPHABET[value & 31])
        value >>= 5
    tail = "".join(ALPHABET[b % 32] for b in uuid.uuid4().bytes[:10])
    return "".join(reversed(head)) + tail


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="data/mind.db")
    parser.add_argument("--account", default="acc_dev")
    parser.add_argument("--device", default="dev_fake_01")
    args = parser.parse_args()
    conn = sqlite3.connect(Path(args.db), timeout=10)
    conn.execute("PRAGMA busy_timeout=5000")
    now = int(time.time() * 1000)

    positives = [2, 2, 2, 1, 2, 3, 3, 3]  # 5 CD / 3 FA
    for index, reaction in enumerate(positives):
        ts = now - 2 * 3600_000 + index * 15 * 60_000
        decision_id = ulid(ts)
        intent_id = ulid(ts + 1)
        conn.execute(
            "INSERT INTO policy_decisions(id, account_id, ts_ms, situation_id, state_id, device_id, proposed,"
            " reason, score, availability, intent_id) VALUES (?,?,?,?,?,?,1,'intent_created',0.62,'open',?)",
            (decision_id, args.account, ts, "sit_default", "seed_state", args.device, intent_id),
        )
        conn.execute(
            "INSERT INTO intents(id, account_id, situation_id, state_id, device_id, kind, text, tone, channel,"
            " priority, expires_at_ms, dedupe_key, evidence_json, status, created_at_ms, scheduled_at_ms)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (intent_id, args.account, "sit_default", "seed_state", args.device, "NOTIFY",
             "评测演示提案", "gentle", "notification", 5, ts + 600000, intent_id, "[]", "acked", ts, ts),
        )
        conn.execute(
            "INSERT INTO feedback(id, account_id, intent_id, device_id, reaction, latency_ms, note, ts_ms)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (ulid(ts + 2), args.account, intent_id, args.device, reaction, 1200, "", ts + 3000),
        )

    for index in range(8):
        ts = now - 4 * 3600_000 + index * 20 * 60_000
        conn.execute(
            "INSERT INTO policy_decisions(id, account_id, ts_ms, situation_id, state_id, device_id, proposed,"
            " reason, score, availability) VALUES (?,?,?,?,?,?,0,'below_gate',0.2,'open')",
            (ulid(ts), args.account, ts, "sit_default", "seed_state", args.device),
        )
        if index < 3:
            conn.execute(
                "INSERT INTO messages(id, conversation_id, account_id, role, content, ts_ms)"
                " VALUES (?,?,?,?,?,?)",
                (ulid(ts + 5 * 60_000), "seed_conv", args.account, "user", "帮我看看明天的安排", ts + 5 * 60_000),
            )
    conn.commit()
    conn.close()
    print("seeded evaluation demo: CD=5 FA=3 MN=3 NR=5")


if __name__ == "__main__":
    main()
