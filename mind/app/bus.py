from __future__ import annotations

import asyncio
import logging
import zlib
from typing import Awaitable, Callable

import paho.mqtt.client as mqtt
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.properties import Properties

from .config import Settings
from .proto.port.v1 import envelope_pb2

log = logging.getLogger("mind.bus")

MAX_COMPRESSED_BYTES = 64 * 1024
MAX_DECOMPRESSED_BYTES = 1024 * 1024
MAX_GZIP_RATIO = 30.0


def decompress_gzip_limited(payload: bytes) -> bytes:
    """限长流式解压，防范 gzip 炸弹与超限包。"""
    if len(payload) > MAX_COMPRESSED_BYTES:
        raise ValueError("compressed_too_large")
    decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
    out = decompressor.decompress(payload, MAX_DECOMPRESSED_BYTES + 1)
    if len(out) > MAX_DECOMPRESSED_BYTES or decompressor.unconsumed_tail:
        raise ValueError("decompressed_too_large")
    out += decompressor.flush()
    if len(out) > MAX_DECOMPRESSED_BYTES:
        raise ValueError("decompressed_too_large")
    if len(out) > MAX_COMPRESSED_BYTES and payload and (len(out) / len(payload)) > MAX_GZIP_RATIO:
        raise ValueError("compression_ratio_exceeded")
    return out

UpstreamHandler = Callable[[str, str, bytes], Awaitable[None]]
PresenceHandler = Callable[[str, str, str], Awaitable[None]]


class MqttBus:
    """MQTT 5 over TLS 的薄封装：只做收发、解压与属性处理，不含业务判断。"""

    def __init__(self, settings: Settings, on_upstream: UpstreamHandler,
                 on_presence: PresenceHandler):
        self.settings = settings
        self.on_upstream = on_upstream
        self.on_presence = on_presence
        self.loop: asyncio.AbstractEventLoop | None = None
        self.client: mqtt.Client | None = None
        self.connected = False

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop
        client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id="mind",
            protocol=mqtt.MQTTv5,
        )
        if self.settings.mqtt_username:
            client.username_pw_set(self.settings.mqtt_username, self.settings.mqtt_password)
        if self.settings.mqtt_use_tls:
            client.tls_set()
        client.on_connect = self._on_connect
        client.on_message = self._on_message
        client.on_disconnect = self._on_disconnect
        client.reconnect_delay_set(min_delay=1, max_delay=30)
        self.client = client
        try:
            client.connect_async(self.settings.mqtt_host, self.settings.mqtt_port, keepalive=30)
            client.loop_start()
        except Exception as exc:  # broker 未启动时 API 仍可用
            log.warning("mqtt connect failed: %s", exc)

    def stop(self) -> None:
        if self.client:
            try:
                self.client.disconnect()
                self.client.loop_stop()
            except Exception:
                pass
        self.connected = False

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if reason_code == 0:
            self.connected = True
            client.subscribe("v1/+/+/up", qos=1)
            client.subscribe("v1/+/+/presence", qos=1)
            log.info("mqtt connected")
        else:
            log.warning("mqtt connect rejected: %s", reason_code)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties=None):
        self.connected = False
        log.warning("mqtt disconnected: %s", reason_code)

    def _on_message(self, client, userdata, msg) -> None:
        try:
            parts = msg.topic.split("/")
            if len(parts) != 4 or parts[0] != "v1":
                return
            account_id, device_id, kind = parts[1], parts[2], parts[3]
            if self.loop is None:
                return
            if kind == "up":
                payload = msg.payload
                props = msg.properties
                encoding = ""
                if props and getattr(props, "UserProperty", None):
                    for key, value in props.UserProperty:
                        if key == "content-encoding":
                            encoding = value
                if encoding == "gzip":
                    try:
                        payload = decompress_gzip_limited(payload)
                    except (ValueError, zlib.error) as exc:
                        log.warning("rejected gzip payload from %s: %s", device_id, exc)
                        return
                future = asyncio.run_coroutine_threadsafe(
                    self.on_upstream(account_id, device_id, payload), self.loop
                )
                future.add_done_callback(self._log_exception)
            elif kind == "presence":
                state = "offline" if msg.payload == b"offline" else "online"
                future = asyncio.run_coroutine_threadsafe(
                    self.on_presence(account_id, device_id, state), self.loop
                )
                future.add_done_callback(self._log_exception)
        except Exception:
            log.exception("mqtt message handling failed")

    @staticmethod
    def _log_exception(future) -> None:
        try:
            future.result()
        except Exception:
            log.exception("async handler failed")

    def publish_down(self, account_id: str, device_id: str, message: envelope_pb2.Downstream,
                     expiry_s: int = 60) -> bool:
        if not self.client:
            return False
        topic = f"v1/{account_id}/{device_id}/down"
        props = Properties(PacketTypes.PUBLISH)
        props.PayloadFormatIndicator = 0
        props.ContentType = "application/x-protobuf"
        props.MessageExpiryInterval = max(1, int(expiry_s))
        info = self.client.publish(topic, message.SerializeToString(), qos=1, properties=props)
        return info.rc == mqtt.MQTT_ERR_SUCCESS
