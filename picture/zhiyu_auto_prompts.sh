#!/usr/bin/env bash
# exp100 全局词库：一键生成单元提示词（DeepSeek，不占 GPU）
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONUNBUFFERED=1 PYTHONUTF8=1

STYLE="${STYLE:-mixed}"
LOG_DIR="${LOG_DIR:-image_gen/out/exp100}"
LOG="$LOG_DIR/library-prompts.log"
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
  if ! "$PYTHON" -c "from image_gen.exp100.locks import FileLock, PRODUCER_LOCK_PATH; FileLock(PRODUCER_LOCK_PATH, blocking=False).acquire()" >/dev/null 2>&1; then
    echo "[prompts] 已有提示词进程在运行，跟踪日志：$LOG"
    echo "[prompts] Ctrl+C 只退出跟踪，不会停止已有进程。"
    show_progress
    start_ticker
    tail -n 40 -f "$LOG"
    exit 0
  fi
fi

echo "[prompts] style=$STYLE"
echo "[prompts] 日志：$LOG"
show_progress
start_ticker
set +e
"$PYTHON" -m image_gen.exp100 library prompts --style "$STYLE" "$@" 2>&1 | tee -a "$LOG"
code=${PIPESTATUS[0]}
set -e
exit "$code"
