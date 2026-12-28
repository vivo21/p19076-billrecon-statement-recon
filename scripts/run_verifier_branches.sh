#!/usr/bin/env bash
# 六分支逐个跑 verifier，原始输出写入 evidence/verifier-<branch>.txt。
# 用法：先 git commit（工作树干净）再执行；结束时回到 main。
set -uo pipefail
cd "$(dirname "$0")/.."
mkdir -p evidence
for b in main solution alt-ref evade-1 evade-2 evade-3; do
  git checkout -q "$b" || { echo "checkout $b failed"; exit 1; }
  echo "===== $b $(git rev-parse HEAD) @ $(date -u +%FT%TZ) ====="
  bash run.sh > "evidence/verifier-$b.txt" 2>&1
  rc=$?
  echo "$b exit=$rc"
done
git checkout -q main
echo "done (back on $(git rev-parse --abbrev-ref HEAD) $(git rev-parse HEAD))"
