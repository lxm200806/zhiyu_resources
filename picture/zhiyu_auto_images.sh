#!/usr/bin/env bash
# exp100 全局词库：一键出图（ComfyUI/GPU + 单元校对网页）
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONUNBUFFERED=1 PYTHONUTF8=1

STYLE="${STYLE:-mixed}"
PORT="${PORT:-8766}"
URL="http://127.0.0.1:${PORT}/"
LOG_DIR="${LOG_DIR:-image_gen/out/exp100}"
LOG="$LOG_DIR/library-images.log"
PYTHON="${PYTHON:-python}"
PROGRESS_EVERY="${PROGRESS_EVERY:-30}"
mkdir -p "$LOG_DIR"
touch "$LOG"

show_progress() {
  "$PYTHON" -m image_gen.exp100 library progress --style "$STYLE" 2>/dev/null || true
}

TICKER_PID=""
cleanup() {
  if [ -n "$TICKER_PID" ]; then
    kill "$TICKER_PID" 2>/dev/null || true
    TICKER_PID=""
  fi
}
trap cleanup EXIT INT TERM

start_ticker() {
  (
    while true; do
      sleep "$PROGRESS_EVERY"
      echo
      show_progress
    done
  ) &
  TICKER_PID=$!
}

if [ "$#" -eq 0 ]; then
  if ! "$PYTHON" -c "from image_gen.exp100.locks import FileLock, GPU_LOCK_PATH; FileLock(GPU_LOCK_PATH, blocking=False).acquire()" >/dev/null 2>&1; then
    echo "[images] 已有出图/校对进程在运行（GPU 锁被占用）。"
    show_progress
    if curl -fsS --max-time 2 "$URL" >/dev/null 2>&1; then
      echo "[images] 校对网站已经在运行：$URL"
      if [ "${NO_OPEN:-0}" != "1" ]; then
        "$PYTHON" -c 'import sys, webbrowser; webbrowser.open(sys.argv[1])' "$URL" || true
      fi
    else
      echo "[images] 但 $URL 没有响应；请先停止已有的出图进程。"
    fi
    exit 0
  fi
fi

echo "[images] style=$STYLE port=$PORT"
echo "[images] 出图 + 校对网页；Ctrl+C 停止"
echo "[images] 网站：$URL"
echo "[images] 日志：$LOG"
show_progress
start_ticker
set +e
"$PYTHON" -m image_gen.exp100 library images --style "$STYLE" --serve --port "$PORT" --no-browser "$@" 2>&1 | tee -a "$LOG"
code=${PIPESTATUS[0]}
set -e
exit "$code"
