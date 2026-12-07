#!/usr/bin/env bash
# 启动心智服务。优先使用仓库内的虚拟环境，其次系统 Python。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

# 选择 Python 解释器：仓库内 .venv > 父目录 .venv（兼容旧布局）> 系统 python3/python
if [ -x "$ROOT/.venv/bin/python" ]; then
  PY="$ROOT/.venv/bin/python"
elif [ -x "$ROOT/../.venv/bin/python" ]; then
  PY="$ROOT/../.venv/bin/python"
else
  PY="$(command -v python3 || command -v python)"
fi

# 加载环境变量：先 .env，再 .env.llm（后者覆盖前者，兼容历史命名）
for f in "$ROOT/.env" "$ROOT/.env.llm"; do
  if [ -f "$f" ]; then
    set -a
    # shellcheck disable=SC1090
    . "$f"
    set +a
  fi
done

exec "$PY" -m mind.app.main
