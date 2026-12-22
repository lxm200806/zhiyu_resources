#!/usr/bin/env bash
# exp100 全局词库：平铺导出已采用的图片（一词一张，PNG）
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONUNBUFFERED=1 PYTHONUTF8=1

STYLE="${STYLE:-mixed}"
DEST="${DEST:-assets/zhiyu/words/png_caiyong}"
LOG_DIR="${LOG_DIR:-image_gen/out/exp100}"
LOG="$LOG_DIR/library-export-caiyong.log"
PYTHON="${PYTHON:-python}"
mkdir -p "$LOG_DIR" "$DEST"
touch "$LOG"

echo "[images-export-caiyong] style=$STYLE dest=$DEST"
echo "[images-export-caiyong] 只导出已采用的图；只写 PNG，不建子目录、不写 sidecar"
echo "[images-export-caiyong] 日志：$LOG"
set +e
"$PYTHON" -m image_gen.exp100 library export-flat --style "$STYLE" --dest "$DEST" --accepted-only "$@" 2>&1 | tee -a "$LOG"
code=${PIPESTATUS[0]}
set -e
exit "$code"
