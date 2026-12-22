"""zhiyu 全局词库：DeepSeek 提示词 + 本地出图 + 人工校对。

入口：python -m image_gen.exp100 ...
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXP100_ROOT = ROOT / "image_gen" / "out" / "exp100"
DB_PATH = EXP100_ROOT / "exp100.sqlite"
PROMPTS_DIR = EXP100_ROOT / "prompts"
ATTEMPTS_DIR = EXP100_ROOT / "attempts"
ACCEPTED_DIR = EXP100_ROOT / "accepted"
LOGS_DIR = EXP100_ROOT / "logs"
CHOSEN_STYLE_PATH = EXP100_ROOT / "chosen_style.json"
KEY_PATHS = (
    ROOT / "image_gen" / "out" / "deepseek_key.txt",
    ROOT / "image_gen" / "deepseek_key.txt",
)
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}


def ensure_dirs() -> None:
    for path in (EXP100_ROOT, PROMPTS_DIR, ATTEMPTS_DIR, ACCEPTED_DIR, LOGS_DIR):
        path.mkdir(parents=True, exist_ok=True)


def rel_to_exp100(path: Path) -> str:
    return str(Path(path).resolve().relative_to(EXP100_ROOT.resolve())).replace("\\", "/")


def exp100_path(rel: str) -> Path:
    return EXP100_ROOT / rel
