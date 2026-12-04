#!/usr/bin/env python3
"""向设备下发一条 ConfigUpdate，用于验证远端配置边界（例如麦克风只能关、不能开）。

这是开发期验证工具：心智服务本身没有配置下发入口，这里直接按既有协议
（`v1/<account>/<device>/down` + `Downstream.config`）发布一条消息。
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import paho.mqtt.client as mqtt

from mind.app.ids import now_ms
from mind.app.proto.port.v1 import envelope_pb2

DEFAULT_DB = Path(__file__).resolve().parents[1] / "data" / "mind.db"


def latest_device(db_path: Path, account_id: str) -> str:
    connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        row = connection.execute(
            "SELECT id FROM devices WHERE account_id=? ORDER BY created_at_ms DESC LIMIT 1",
            (account_id,),
        ).fetchone()
    finally:
        connection.close()
    if not row:
        raise SystemExit(f"数据库里找不到账户 {account_id} 的设备")
    return row[0]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--account", default="acc_dev")
    parser.add_argument("--device", default="")
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=1883)
    parser.add_argument("kv", nargs="+", help="形如 probe.audio.enabled=true 的键值对")
    args = parser.parse_args()

    device_id = args.device or latest_device(Path(args.db), args.account)
    kv = {}
    for item in args.kv:
        key, _, value = item.partition("=")
        if not key or not _:
            raise SystemExit(f"参数格式应为 key=value：{item}")
        kv[key] = value

    message = envelope_pb2.Downstream(
        msg_id=f"config-{now_ms()}",
        account_id=args.account,
        device_id=device_id,
        sent_at_ms=now_ms(),
        schema_version=1,
        config=envelope_pb2.ConfigUpdate(kv=kv),
    )

    client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id="config-tool",
        protocol=mqtt.MQTTv5,
    )
    client.connect(args.host, args.port, keepalive=15)
    client.loop_start()
    time.sleep(0.5)
    topic = f"v1/{args.account}/{device_id}/down"
    info = client.publish(topic, message.SerializeToString(), qos=1)
    info.wait_for_publish(timeout=5)
    client.loop_stop()
    client.disconnect()
    print(f"published -> {topic}: {kv}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
