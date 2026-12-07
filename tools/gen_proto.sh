#!/usr/bin/env bash
# 从 proto/port/v1 生成 Python 与 Java 代码。协议是唯一真源，两侧都不手改生成物。
# protoc 优先级：环境变量 PROTOC > 系统 protoc > 仓库内 .toolchain/protoc.bin > 父目录 .toolchain
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"

PROTOC="${PROTOC:-}"
if [ -z "$PROTOC" ]; then
  if command -v protoc >/dev/null 2>&1; then
    PROTOC="protoc"
  elif [ -x "$ROOT/.toolchain/protoc.bin" ]; then
    PROTOC="$ROOT/.toolchain/protoc.bin"
  elif [ -x "$ROOT/../.toolchain/protoc.bin" ]; then
    PROTOC="$ROOT/../.toolchain/protoc.bin"
  fi
fi
if [ -z "$PROTOC" ]; then
  echo "protoc not found. Install protobuf-compiler, or set PROTOC=/path/to/protoc" >&2
  exit 1
fi

mkdir -p "$ROOT/mind/app/proto" "$ROOT/android/app/src/main/java"

"$PROTOC" \
  -I "$ROOT/proto" \
  --python_out="$ROOT/mind/app/proto" \
  --java_out="lite:$ROOT/android/app/src/main/java" \
  "$ROOT/proto/port/v1/envelope.proto"

# Python 包标记
touch "$ROOT/mind/app/proto/__init__.py"
mkdir -p "$ROOT/mind/app/proto/port" "$ROOT/mind/app/proto/port/v1"
touch "$ROOT/mind/app/proto/port/__init__.py" "$ROOT/mind/app/proto/port/v1/__init__.py"

echo "generated: mind/app/proto/port/v1/envelope_pb2.py"
echo "generated: android/app/src/main/java/com/vc/companion/port/v1/*.java"
