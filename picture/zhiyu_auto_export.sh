#!/usr/bin/env bash
# exp100 全局词库：一键导出已采用的单元图
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONUNBUFFERED=1 PYTHONUTF8=1

STYLE="${STYLE:-mixed}"
DEST="${DEST:-assets/zhiyu_library}"
LOG_DIR="${LOG_DIR:-image_gen/out/exp100}"
LOG="$LOG_DIR/library-export.log"
PYTHON="${PYTHON:-python}"
mkdir -p "$LOG_DIR"
touch "$LOG"

echo "[export] style=$STYLE dest=$DEST"
echo "[export] 日志：$LOG"
set +e
"$PYTHON" -m image_gen.exp100 library export --style "$STYLE" --dest "$DEST" "$@" 2>&1 | tee -a "$LOG"
code=${PIPESTATUS[0]}
set -e
exit "$code"
