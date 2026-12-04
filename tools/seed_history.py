#!/usr/bin/env python3
"""生成两周合成历史，用于验证信号发现回路（开发/演示用，写入本机 SQLite）。"""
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
    parser.add_argument("--days", type=int, default=14)
    parser.add_argument("--per-day", type=int, default=10)
    args = parser.parse_args()

    db = Path(args.db)
    conn = sqlite3.connect(db, timeout=10)
    conn.execute("PRAGMA busy_timeout=5000")
    now = int(time.time() * 1000)
    day = 86400 * 1000
    inserted = 0

    conn.execute(
        "INSERT INTO event_catalog(account_id, type, first_seen_ms, last_seen_ms, count, stats_json)"
        " VALUES (?,?,?,?,?,?) ON CONFLICT(account_id, type) DO NOTHING",
        (args.account, "sys.screen_off", now - args.days * day, now, 1, "{}"),
    )

    for day_index in range(args.days):
        for slot in range(args.per_day):
            created = now - (args.days - day_index) * day + slot * (day // args.per_day)
            intent_id = ulid(created)
            exposed = slot % 2 == 0
            # 训练窗与 holdout 都保持正相关，才能通过假发现闸
            replied = exposed and (slot % 10 != 8)
            conn.execute(
                "INSERT INTO intents(id, account_id, situation_id, state_id, device_id, kind, text, tone,"
                " channel, priority, expires_at_ms, dedupe_key, evidence_json, status, created_at_ms,"
                " scheduled_at_ms, retry_count) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0)",
                (intent_id, args.account, "sit_default", None, args.device, "NOTIFY", "合成历史", "gentle",
                 "notification", 5, created + 600000, intent_id, "[]", "acked", created, created),
            )
            if exposed:
                conn.execute(
                    "INSERT OR IGNORE INTO events(id, account_id, device_id, ts_ms, duration_ms, type,"
                    " attrs_json, confidence, local_ctx, path, ingested_at_ms)"
                    " VALUES (?,?,?,?,0,'sys.screen_off','{}',1.0,'seed','realtime',?)",
                    (ulid(created - 600000), args.account, args.device, created - 600000, created),
                )
            conn.execute(
                "INSERT INTO feedback(id, account_id, intent_id, device_id, reaction, latency_ms, note, ts_ms)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (ulid(created), args.account, intent_id, args.device, 2 if replied else 0, 1200,
                 "", created + 3000),
            )
            inserted += 1
    conn.commit()
    conn.close()
    print(f"seeded {inserted} intents/feedback with sys.screen_off correlation")


if __name__ == "__main__":
    main()
