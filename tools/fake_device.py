#!/usr/bin/env python3
"""假设备：只用 port.v1 协议与心智交互，验证阶段 1–7，不依赖手机。"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import random
import signal
import sys
import time
from datetime import datetime

import paho.mqtt.client as mqtt
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.properties import Properties

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "mind"))
from app.proto.port.v1 import envelope_pb2  # noqa: E402

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def ulid() -> str:
    value = int(time.time() * 1000)
    chars = []
    for _ in range(10):
        chars.append(ALPHABET[value & 31])
        value >>= 5
    random_part = int.from_bytes(os.urandom(10), "big")
    tail = []
    for _ in range(16):
        tail.append(ALPHABET[random_part & 31])
        random_part >>= 5
    return "".join(reversed(chars)) + "".join(reversed(tail))


def now_ms() -> int:
    return int(time.time() * 1000)


class FakeDevice:
    def __init__(self, args):
        self.args = args
        self.account_id = args.account
        self.device_id = args.device
        self.offset_ms = 0
        self.pending: dict[str, int] = {}
        self.received_intents: list[str] = []
        self.client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=self.device_id,
            protocol=mqtt.MQTTv5,
        )
        self.client.on_connect = self.on_connect
        self.client.on_message = self.on_message
        self.client.will_set(
            f"v1/{self.account_id}/{self.device_id}/presence",
            "offline",
            qos=1,
            retain=True,
            properties=self._will_props(),
        )

    @staticmethod
    def _will_props() -> Properties:
        props = Properties(PacketTypes.WILLMESSAGE)
        props.WillDelayInterval = 10
        props.PayloadFormatIndicator = 0
        return props

    def start(self) -> None:
        self.client.connect(self.args.host, self.args.port, keepalive=30)
        self.client.loop_start()
        time.sleep(1)
        self.publish_presence("online")
        self.send_manifest()
        self.send_heartbeat()
        time.sleep(1.5)
        if self.args.scenario == "backfill":
            self.send_backfill()
        self.send_live_batch()
        if self.args.duration:
            deadline = time.time() + self.args.duration
            while time.time() < deadline:
                time.sleep(5)
                self.send_live_batch()
                self.retry_pending()
        else:
            try:
                while True:
                    time.sleep(5)
                    self.send_live_batch()
                    self.retry_pending()
            except KeyboardInterrupt:
                pass
        self.shutdown()

    def shutdown(self) -> None:
        self.publish_presence("offline")
        time.sleep(0.3)
        self.client.disconnect()
        self.client.loop_stop()

    def publish_presence(self, state: str) -> None:
        props = Properties(PacketTypes.PUBLISH)
        props.PayloadFormatIndicator = 0
        self.client.publish(
            f"v1/{self.account_id}/{self.device_id}/presence", state, qos=1, retain=True, properties=props
        )
        print(f"[presence] {state}")

    def send(self, body_field: str, body, compress: bool = False) -> str:
        msg_id = ulid()
        message = envelope_pb2.Upstream(
            msg_id=msg_id,
            account_id=self.account_id,
            device_id=self.device_id,
            sent_at_ms=now_ms(),
            schema_version=1,
            **{body_field: body},
        )
        payload = message.SerializeToString()
        props = Properties(PacketTypes.PUBLISH)
        props.PayloadFormatIndicator = 0
        props.ContentType = "application/x-protobuf"
        if compress:
            payload = gzip.compress(payload)
            props.UserProperty = [("content-encoding", "gzip")]
        info = self.client.publish(
            f"v1/{self.account_id}/{self.device_id}/up", payload, qos=1, properties=props
        )
        self.pending[msg_id] = info.mid
        return msg_id

    def send_manifest(self) -> None:
        sensors = [
            ("usage.app", 0, False),
            ("notif.meta", 0, False),
            ("motion.activity", 0, False),
            ("motion.step", 0, False),
            ("audio.energy", 0, True),
            ("env.light", 0, False),
            ("power.battery", 0, False),
            ("net.wifi", 0, False),
            ("input.rhythm", 0, False),
            ("sys.screen", 0, False),
            ("sys.alarm", 0, False),
        ]
        manifest = envelope_pb2.CapabilityManifest(
            form_factor="phone",
            fw_version="fake-1.0",
            sensors=[envelope_pb2.SensorCapability(capability=c, sample_hz=h, on_device_model=m)
                     for c, h, m in sensors],
            actuators=[
                envelope_pb2.ActuatorCapability(capability="notification", max_len=200, interruptible=True),
                envelope_pb2.ActuatorCapability(capability="speech.tts", max_len=200, interruptible=True),
                envelope_pb2.ActuatorCapability(capability="haptic", max_len=0, interruptible=True),
            ],
            presence=envelope_pb2.PresencePolicy(mode=envelope_pb2.PresencePolicy.ALWAYS_ON,
                                                 battery_floor_pct=15, duty_cycle_pct=100),
        )
        self.send("manifest", manifest)
        print("[up] manifest")

    def send_heartbeat(self) -> None:
        self.send(
            "heartbeat",
            envelope_pb2.Heartbeat(
                device_monotonic_ms=int(time.monotonic() * 1000),
                device_wall_ms=now_ms(),
                battery_pct=78,
                queue_depth=len(self.pending),
            ),
        )

    def event(self, event_type: str, attrs: dict, ts_ms: int | None = None,
              duration_ms: int = 0, confidence: float = 0.95) -> envelope_pb2.Event:
        return envelope_pb2.Event(
            event_id=ulid(),
            ts_ms=ts_ms or (now_ms() + self.offset_ms),
            duration_ms=duration_ms,
            type=event_type,
            attrs={k: str(v) for k, v in attrs.items()},
            confidence=confidence,
            local_ctx="fake_device",
        )

    def send_events(self, events: list[envelope_pb2.Event]) -> None:
        self.send("events", envelope_pb2.EventBatch(events=events), compress=len(events) > 20)
        print(f"[up] {len(events)} events: {', '.join(e.type for e in events[:6])}")

    def send_live_batch(self) -> None:
        hour = datetime.now().hour
        events = [
            self.event("power.battery", {"pct": random.randint(35, 95), "charging": "false"}),
            self.event("sys.screen", {"on": "true", "unlocked_ms": random.randint(200, 900)}),
            self.event("usage.app", {"pkg": random.choice(
                ["com.tencent.mm", "com.ss.android.ugc.aweme", "com.android.chrome", "com.tencent.mobileqq"]),
                "fg_ms": random.randint(30000, 120000)}),
            self.event("motion.activity", {"activity": random.choice(["still", "walking"]),
                                           "confidence": 0.82}),
            self.event("motion.step", {"count": random.randint(100, 4000)}),
            self.event("env.light", {"lux": random.randint(5, 800)}),
            self.event("audio.energy", {"db": random.randint(-70, -30), "window": 5000}),
        ]
        if random.random() < 0.6:
            events.append(self.event("notif.meta", {
                "app": random.choice(["com.tencent.mm", "com.tencent.mobileqq"]),
                "sender_hmac": "a3f9c1",
                "priority": random.choice(["normal", "high"]),
            }))
        events.append(self.event("input.rhythm", {"chars_per_min": random.randint(20, 180),
                                                 "deletes_per_min": random.randint(0, 12)}))
        self.send_events(events)

    def send_backfill(self) -> None:
        """2 小时前的事件：必须只回补、绝不触发主动表达。"""
        old = now_ms() - 2 * 3600 * 1000
        events = [
            self.event("usage.app", {"pkg": "com.tencent.mm", "fg_ms": 60000}, ts_ms=old),
            self.event("sys.screen", {"on": "false", "unlocked_ms": 0}, ts_ms=old + 1000),
            self.event("power.battery", {"pct": 42, "charging": "false"}, ts_ms=old + 2000),
        ]
        print("[up] backfill events (2h ago)")
        self.send_events(events)

    def retry_pending(self) -> None:
        if len(self.pending) > 3:
            print(f"[warn] {len(self.pending)} unacked messages (will retry on reconnect)")

    def on_connect(self, client, userdata, flags, reason_code, properties=None):
        print(f"[mqtt] connected rc={reason_code}")
        client.subscribe(f"v1/{self.account_id}/{self.device_id}/down", qos=1)

    def on_message(self, client, userdata, msg):
        body = envelope_pb2.Downstream()
        try:
            body.ParseFromString(msg.payload)
        except Exception:
            return
        kind = body.WhichOneof("body")
        if kind == "ack":
            self.pending.pop(body.ack.ack_msg_id, None)
            print(f"[ack] {body.ack.ack_msg_id} {envelope_pb2.Ack.Result.Name(body.ack.result)}"
                  f" {body.ack.reason}".rstrip())
        elif kind == "time_sync":
            server = body.time_sync.server_wall_ms
            device = now_ms()
            self.offset_ms = server - device
            print(f"[time] offset={self.offset_ms}ms")
        elif kind == "intent":
            intent = body.intent
            self.received_intents.append(intent.text)
            print(f"\n[INTENT] kind={envelope_pb2.Intent.IntentKind.Name(intent.kind)}"
                  f" tone={intent.tone} situation={intent.situation_id}\n  {intent.text}\n")
            if self.args.reaction:
                time.sleep(1.0)
                self.send_feedback(intent, body.msg_id)
        elif kind == "config":
            print(f"[config] {dict(body.config.kv)}")

    def send_feedback(self, intent, intent_msg_id: str) -> None:
        self.send(
            "feedback",
            envelope_pb2.Feedback(
                intent_id=intent_msg_id if self.args.feedback_by_msg_id else intent_msg_id,
                device_id=self.device_id,
                reaction=getattr(envelope_pb2.Feedback, self.args.reaction),
                latency_ms=1200,
                note="",
            ),
        )
        print(f"[up] feedback {self.args.reaction}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default=os.environ.get("MIND_MQTT_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("MIND_MQTT_PORT", "1883")))
    parser.add_argument("--account", default="acc_dev")
    parser.add_argument("--device", default="dev_fake_01")
    parser.add_argument("--scenario", choices=["live", "backfill"], default="live")
    parser.add_argument("--reaction", default="REPLIED",
                        choices=["", "IGNORED", "OPENED", "REPLIED", "DISMISSED", "COMPLAINED"])
    parser.add_argument("--duration", type=int, default=0)
    parser.add_argument("--feedback-by-msg-id", action="store_true")
    args = parser.parse_args()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    FakeDevice(args).start()


if __name__ == "__main__":
    main()
