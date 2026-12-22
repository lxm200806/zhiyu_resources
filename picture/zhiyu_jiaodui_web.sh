#!/usr/bin/env bash
# exp100 全局词库：一键打开校对网站；没在运行则启动 library serve
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONUNBUFFERED=1 PYTHONUTF8=1

STYLE="${STYLE:-mixed}"
PORT="${PORT:-8766}"
URL="http://127.0.0.1:${PORT}/"
LOG_DIR="${LOG_DIR:-image_gen/out/exp100}"
LOG="$LOG_DIR/library-web.log"
PYTHON="${PYTHON:-python}"
mkdir -p "$LOG_DIR"
touch "$LOG"

if curl -fsS --max-time 2 "$URL" >/dev/null 2>&1; then
  echo "[web] 校对网站已运行：$URL"
  if [ "${NO_OPEN:-0}" != "1" ]; then
    "$PYTHON" -c 'import sys, webbrowser; webbrowser.open(sys.argv[1])' "$URL" || true
  fi
  exit 0
fi

echo "[web] 校对网站没在运行，启动 library serve（不自动跑单元）"
echo "[web] 网站：$URL"
echo "[web] 日志：$LOG"
set +e
if [ "${NO_OPEN:-0}" = "1" ]; then
  "$PYTHON" -m image_gen.exp100 library serve --style "$STYLE" --port "$PORT" --no-browser "$@" 2>&1 | tee -a "$LOG"
else
  "$PYTHON" -m image_gen.exp100 library serve --style "$STYLE" --port "$PORT" "$@" 2>&1 | tee -a "$LOG"
fi
code=${PIPESTATUS[0]}
set -e
exit "$code"
