"""从模型输出里提取 JSON（DeepSeek JSON 模式的兜底解析）。"""

from __future__ import annotations

import json
import re
from typing import Any

_THINK = re.compile(r"<think>.*?</think>", re.S | re.I)
_FENCE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.S | re.I)
_JSON_OBJ = re.compile(r"\{.*\}", re.S)
_JSON_ANY = re.compile(r"(\{.*\}|\[.*\])", re.S)
_TRAIL_COMMA = re.compile(r",(\s*[}\]])")
_PY_LIT = (
    (re.compile(r":\s*True\b"), ": true"),
    (re.compile(r":\s*False\b"), ": false"),
    (re.compile(r":\s*None\b"), ": null"),
)


def _as_object(data: Any) -> dict:
    if not isinstance(data, dict):
        raise ValueError("JSON is not an object")
    return data


def _quote_unquoted_values(blob: str) -> str:
    out: list[str] = []
    i = 0
    n = len(blob)
    in_str = False
    escape = False
    expect_value = False
    while i < n:
        ch = blob[i]
        if in_str:
            out.append(ch)
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            expect_value = False
            out.append(ch)
            i += 1
            continue
        if ch in ",}]":
            expect_value = False
            out.append(ch)
            i += 1
            continue
        if ch == ":":
            expect_value = True
            out.append(ch)
            i += 1
            continue
        if expect_value and ch.isspace():
            out.append(ch)
            i += 1
            continue
        if expect_value:
            expect_value = False
            rest = blob[i:]
            literal = next(
                (
                    lit
                    for lit in ("true", "false", "null")
                    if rest.startswith(lit)
                    and (len(rest) == len(lit) or not (rest[len(lit)].isalnum() or rest[len(lit)] == "_"))
                ),
                None,
            )
            if rest[:1] == '"':
                in_str = True
                out.append(ch)
                i += 1
                continue
            if literal or (rest[:1] in "{[0123456789-"):
                out.append(ch)
                i += 1
                continue
            j = i
            while j < n and blob[j] not in ",}\n":
                j += 1
            val = blob[i:j].rstrip()
            if not val:
                out.append(ch)
                i += 1
                continue
            out.append('"' + val.replace("\\", "\\\\").replace('"', '\\"') + '"')
            i = j
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _repair_json(blob: str) -> str:
    text = blob
    for pat, repl in _PY_LIT:
        text = pat.sub(repl, text)
    text = _TRAIL_COMMA.sub(r"\1", text)
    return _quote_unquoted_values(text)


def parse_json(text: str) -> Any:
    raw = (text or "").strip()
    raw = _THINK.sub("", raw).strip()
    fence = _FENCE.search(raw)
    if fence:
        raw = fence.group(1).strip()
    match = _JSON_ANY.search(raw) or _JSON_OBJ.search(raw)
    if not match:
        raise ValueError("no JSON")
    blob = match.group(0)
    last: Exception | None = None
    for cand in (blob, _repair_json(blob)):
        try:
            data = json.loads(cand)
        except Exception as exc:
            last = exc
            try:
                data, _ = json.JSONDecoder().raw_decode(cand)
            except Exception as exc2:
                last = exc2
                continue
        if isinstance(data, (dict, list)):
            return data
        last = ValueError("JSON is not an object or array")
    raise last or ValueError("no JSON")


def parse_json_object(text: str) -> dict:
    return _as_object(parse_json(text))
