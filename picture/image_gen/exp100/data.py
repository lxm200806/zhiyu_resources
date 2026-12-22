"""单元词表与 senses 词典补全（exp100 自包含）。"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Iterable

from . import ROOT

ZHIYU_DIR = ROOT / "zhiyu"
SENSES_DIR = ROOT / "senses"
BOOK_FILES = (
    "zhiyu-a1.json",
    "zhiyu-a2.json",
    "zhiyu-b1.json",
    "zhiyu-b2.json",
    "zhiyu-c1.json",
    "zhiyu-c2.json",
)
_POS_SAFE = re.compile(r"[^a-z0-9]+")


def stem_for_key(key: str) -> str:
    text = str(key)
    if "::" in text:
        lemma, pos = text.split("::", 1)
    else:
        lemma, pos = text, ""
    stem = lemma.strip().lower().replace(" ", "_").replace("-", "_")
    stem = _POS_SAFE.sub("_", stem).strip("_")
    if pos:
        pos_part = _POS_SAFE.sub("_", pos.strip().lower()).strip("_")
        return f"{stem}__{pos_part}"
    return stem


def pick_meaning(rec: dict, index: int) -> dict | None:
    meanings = rec.get("meanings")
    if not isinstance(meanings, list) or not meanings:
        return None
    if index < 0 or index >= len(meanings):
        index = 0
    item = meanings[index]
    if not isinstance(item, dict):
        return None
    meaning = item.get("meaning") if isinstance(item.get("meaning"), dict) else {}
    zh = str(meaning.get("zh") or "").strip()
    en = str(meaning.get("en") or "").strip()
    sentences = [s for s in item.get("sentences") or [] if isinstance(s, dict) and s.get("en")]
    basic = next((s for s in sentences if s.get("role") == "basic"), None)
    sentence = str((basic or (sentences[0] if sentences else {})).get("en") or "").strip()
    if not (zh or en or sentence):
        return None
    return {"zh": zh, "en": en, "sentence": sentence, "pos": str(item.get("pos") or "")}


@lru_cache(maxsize=1)
def _senses() -> dict[str, dict]:
    index: dict[str, dict] = {}
    for path in sorted(SENSES_DIR.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except OSError:
            continue
        if not isinstance(payload, dict):
            continue
        for word, rec in payload.items():
            if isinstance(rec, dict):
                index[str(word)] = rec
                index.setdefault(str(word).lower(), rec)
    return index


@lru_cache(maxsize=1)
def _zhiyu_map() -> dict[str, dict]:
    out: dict[str, dict] = {}
    for fname in BOOK_FILES:
        path = ZHIYU_DIR / fname
        if not path.exists():
            continue
        payload = json.loads(path.read_text(encoding="utf-8"))
        level = str(payload.get("level") or fname.split("-")[-1].split(".")[0].upper())
        for item in payload.get("words") or []:
            if not isinstance(item, dict):
                continue
            word = str(item.get("word") or "").strip()
            if not word:
                continue
            tags = item.get("tags") if isinstance(item.get("tags"), list) else []
            theme = next(
                (str(tag).split(":", 1)[1] for tag in tags if str(tag).startswith("theme:")),
                "uncategorized",
            )
            out.setdefault(word.lower(), {"word": word, "level": level or "custom", "theme": theme})
    return out


def unique_stem(word: str, used: set[str], max_len: int = 60) -> str:
    base = (stem_for_key(word) or "word")[:max_len]
    stem = base
    n = 2
    while stem.lower() in used:
        stem = f"{base[: max_len - 6]}__{n}"
        n += 1
    used.add(stem.lower())
    return stem


def build_records(words: Iterable[str]) -> list[dict]:
    """把单元单词补全为记录，保持顺序并分配唯一 stem。"""
    senses = _senses()
    zmap = _zhiyu_map()
    used: set[str] = set()
    records: list[dict] = []
    for seq, raw in enumerate(words, start=1):
        word = str(raw).strip()
        if not word:
            continue
        rec = senses.get(word) or senses.get(word.lower()) or {}
        ctx = pick_meaning(rec, 0) or {}
        z = zmap.get(word.lower(), {})
        records.append(
            {
                "seq": seq,
                "word": word,
                "stem": unique_stem(word, used),
                "level": str(z.get("level") or "custom"),
                "theme": str(z.get("theme") or "uncategorized"),
                "pos": str(ctx.get("pos") or ""),
                "meaning_zh": str(ctx.get("zh") or ""),
                "meaning_en": str(ctx.get("en") or ""),
                "sentence": str(ctx.get("sentence") or ""),
            }
        )
    return records
