#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
# 本地 LLM 配置（如存在）：显式 export，避免子进程丢环境变量。
if [ -f "$ROOT/.env.llm" ]; then
  set -a
  # shellcheck disable=SC1091
  . "$ROOT/.env.llm"
  set +a
fi
exec "$ROOT/../.venv/bin/python" -m mind.app.main
