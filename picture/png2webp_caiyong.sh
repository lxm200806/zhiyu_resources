#!/usr/bin/env bash
# 已采用 PNG → 多尺寸 WebP（png_caiyong → webp_caiyong/512,256,128,64）
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONUNBUFFERED=1 PYTHONUTF8=1

SRC="${SRC:-assets/zhiyu/words/png_caiyong}"
OUT="${OUT:-assets/zhiyu/words/webp_caiyong}"
SIZES="${SIZES:-512,256,128,64}"
QUALITY="${QUALITY:-82}"
WORKERS="${WORKERS:-8}"
PYTHON="${PYTHON:-python}"

"$PYTHON" png2webp/convert.py \
  --src "$SRC" --out "$OUT" --sizes "$SIZES" \
  --quality "$QUALITY" --workers "$WORKERS" "$@"
