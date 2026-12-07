#!/usr/bin/env bash
# 开发期 broker：只绑 127.0.0.1:1883，供 mind 与模拟器（10.0.2.2）使用。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
# 默认官方镜像；国内可改用镜像源：
#   MOSQUITTO_IMAGE=docker.m.daocloud.io/library/eclipse-mosquitto:2 ./start_broker.sh
IMAGE="${MOSQUITTO_IMAGE:-eclipse-mosquitto:2}"
docker rm -f vc-mosquitto >/dev/null 2>&1 || true
docker run -d --name vc-mosquitto --network host \
  -v "$ROOT/mosquitto.conf:/mosquitto/config/mosquitto.conf:ro" \
  "$IMAGE"
sleep 1
docker logs vc-mosquitto 2>&1 | tail -3
