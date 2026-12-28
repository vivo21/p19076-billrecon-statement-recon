#!/usr/bin/env bash
# billrecon 判分入口（house 模式）：
# 1) venv 离线装依赖（vendor/wheels，--no-index，无网络判分可跑）
# 2) npm ci（判分器依赖：vitest + pg）
# 3) vitest 26 例（harness.mts 默认导出重建库/种子/起桩+服务，收尾 exit 钩子回收）
set -euo pipefail
cd "$(dirname "$0")"

PY="python"
if [ -x ".venv/Scripts/python.exe" ]; then PY=".venv/Scripts/python.exe";
elif [ -x ".venv/bin/python" ]; then PY=".venv/bin/python"; fi

if [ ! -x "$PY" ] || ! "$PY" -c "import django" >/dev/null 2>&1; then
  echo "[run] creating venv + installing offline wheels"
  "$PY" -m venv .venv 2>/dev/null || python -m venv .venv
  if [ -x ".venv/Scripts/python.exe" ]; then PY=".venv/Scripts/python.exe";
  elif [ -x ".venv/bin/python" ]; then PY=".venv/bin/python"; fi
  "$PY" -m pip install -q --no-index --find-links vendor/wheels -r requirements.txt
fi

if [ ! -d node_modules ]; then
  echo "[run] npm ci"
  npm ci --no-audit --no-fund
fi

echo "[run] vitest"
exec npx vitest run --config verifier/vitest.config.ts --reporter=verbose