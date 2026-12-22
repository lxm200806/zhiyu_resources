"""JSON 配置读取与原子写入。"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path


def load_json_config(name: str) -> dict:
    path = Path(__file__).resolve().parent / "config" / name
    return json.loads(path.read_text(encoding="utf-8"))


def write_json_atomic(path: Path, payload: object, *, retries: int = 6) -> None:
    """先写临时文件再替换，Windows 上文件被占用时会重试。"""
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    tmp = dest.with_name(dest.name + ".tmp")
    last: OSError | None = None
    for attempt in range(retries):
        try:
            tmp.write_text(data, encoding="utf-8")
            os.replace(tmp, dest)
            return
        except OSError as exc:
            last = exc
            time.sleep(0.25 * (attempt + 1))
    if tmp.exists():
        try:
            tmp.unlink()
        except OSError:
            pass
    raise last or OSError(f"无法写入 {dest}")
