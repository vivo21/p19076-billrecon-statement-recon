#!/usr/bin/env bash
# billrecon 判分入口：
# 1) venv 离线装依赖（vendor/wheels，--no-index，无网络判分可跑；wheel 不匹配时回退在线安装）
# 2) 前端判分依赖：已有 node_modules 直接用；否则 npm ci，缺 npm 时回退 pnpm
# 3) vitest 26 例（harness.mts 负责 DROP/CREATE 库、migrate、seed、起桩起服务与收尾回收）
set -euo pipefail
cd "$(dirname "$0")"

PY="${PYTHON:-python}"
if ! command -v "$PY" >/dev/null 2>&1; then PY="python3"; fi

if [ -x ".venv/Scripts/python.exe" ]; then PY=".venv/Scripts/python.exe";
elif [ -x ".venv/bin/python" ]; then PY=".venv/bin/python"; fi

if [ ! -x "$PY" ] || ! "$PY" -c "import django" >/dev/null 2>&1; then
  echo "[run] creating venv + installing offline wheels"
  "$PY" -m venv .venv 2>/dev/null || python3 -m venv .venv
  if [ -x ".venv/Scripts/python.exe" ]; then PY=".venv/Scripts/python.exe";
  elif [ -x ".venv/bin/python" ]; then PY=".venv/bin/python"; fi
  "$PY" -m pip install -q --no-index --find-links vendor/wheels -r requirements.txt \
    || "$PY" -m pip install -q -r requirements.txt
fi

if [ ! -f "node_modules/vitest/vitest.mjs" ]; then
  if command -v npm >/dev/null 2>&1; then
    echo "[run] npm ci"
    npm ci --no-audit --no-fund
  elif command -v pnpm >/dev/null 2>&1; then
    echo "[run] pnpm install"
    pnpm install --frozen-lockfile
  else
    echo "[run] node_modules missing and neither npm nor pnpm is available" >&2
    exit 1
  fi
fi

NODE="${NODE_BIN:-node}"
if ! command -v "$NODE" >/dev/null 2>&1; then
  echo "[run] node not found (set NODE_BIN=/path/to/node)" >&2
  exit 1
fi

echo "[run] vitest"
exec "$NODE" node_modules/vitest/vitest.mjs run --config verifier/vitest.config.ts --reporter=verbose
