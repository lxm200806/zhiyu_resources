"""DeepSeek 提示词客户端（stdlib urllib，JSON 模式）。"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from image_gen.catalog import load_json_config, write_json_atomic

from . import KEY_PATHS, PROMPTS_DIR
from .jsonutil import parse_json_object

SYSTEM_PROMPT = """You are a senior illustrator and art director creating images for vocabulary flashcards for school-age English learners.
Your job: understand the target word's exact meaning and emotional tone, then design ONE clear, attractive image that makes that word feel obvious to a learner who sees only the picture.

Hard rules (the only hard rules):
- The image must contain NO written words, letters, numbers, labels, signs, logos, or watermarks anywhere.
- Gentle, child-safe, all ages.
- The image must clearly express the target word's meaning and mood; use one coherent scene, not a collage of unrelated ideas.

Do NOT impose rigid rules about palette color, doodle count, object count, object size, or empty-space ratio. Let the composition breathe naturally within the requested medium and let the mood choose the colors.

Return ONLY one JSON object, with no markdown:
{"prompt_en": "...", "negative_en": "...", "rationale_zh": "..."}

- prompt_en: English image-generation prompt, about 30-100 words, visual content only. Describe the scene, subject, objects, and mood; no camera/technical boilerplate. Do not include any word that would need to be written in the image.
- negative_en: a short English list of things to avoid, or an empty string.
- rationale_zh: one natural Chinese sentence explaining how the image expresses the word and its mood."""


class DeepSeekError(RuntimeError):
    pass


def _config() -> dict:
    return load_json_config("exp100.json")


def _read_key_file(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError:
        return ""
    return text.strip().strip('"').strip("'").strip()


def load_api_key(key_file: str | None = None) -> str:
    if key_file:
        key = _read_key_file(Path(key_file))
        if key:
            return key
        raise DeepSeekError(f"key 文件为空或不存在：{key_file}")
    env = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if env:
        return env
    for path in KEY_PATHS:
        key = _read_key_file(path)
        if key:
            return key
    locations = " 或 ".join(str(p) for p in KEY_PATHS)
    raise DeepSeekError(
        "没有找到 DeepSeek API key。请设置环境变量 DEEPSEEK_API_KEY，"
        f"或把 key 写入：{locations}"
    )


def _post_json(url: str, payload: dict, key: str, timeout: int) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def chat_json(
    system: str,
    user: str,
    *,
    temperature: float | None = None,
    max_tokens: int | None = None,
    key_file: str | None = None,
) -> dict:
    cfg = _config()["deepseek"]
    key = load_api_key(key_file)
    url = str(cfg["base"]).rstrip("/") + str(cfg.get("path") or "/chat/completions")
    payload = {
        "model": cfg.get("model") or "deepseek-chat",
        "stream": False,
        "temperature": float(temperature if temperature is not None else cfg.get("temperature", 0.7)),
        "max_tokens": int(max_tokens or cfg.get("max_tokens", 700)),
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    timeout = int(cfg.get("timeout", 90))
    last: Exception | None = None
    for attempt in range(3):
        try:
            data = _post_json(url, payload, key, timeout)
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")[:500]
            if exc.code in (429, 500, 502, 503, 504) and attempt < 2:
                last = DeepSeekError(f"DeepSeek HTTP {exc.code}：{body}")
                time.sleep(1.0 + attempt * 2)
                continue
            if exc.code in (401, 403):
                raise DeepSeekError("DeepSeek key 无效或没有权限（401/403）") from exc
            if exc.code == 402:
                raise DeepSeekError("DeepSeek 余额不足（402）") from exc
            raise DeepSeekError(f"DeepSeek HTTP {exc.code}：{body}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            last = DeepSeekError(f"DeepSeek 连接失败：{exc}")
            if attempt < 2:
                time.sleep(1.0 + attempt * 2)
                continue
            raise last from exc

        choices = data.get("choices") or []
        if not choices:
            raise DeepSeekError(f"DeepSeek 没有返回 choices：{str(data)[:300]}")
        choice = choices[0] or {}
        if choice.get("finish_reason") == "length":
            raise DeepSeekError("DeepSeek 输出被截断（finish_reason=length）")
        content = ((choice.get("message") or {}).get("content") or "").strip()
        if not content:
            raise DeepSeekError("DeepSeek 返回空内容")
        try:
            return parse_json_object(content)
        except Exception as exc:  # noqa: BLE001
            raise DeepSeekError(f"DeepSeek 返回的不是合法 JSON：{content[:300]}") from exc
    raise last or DeepSeekError("DeepSeek 请求失败")


def _clean_prompt(value: Any) -> str:
    text = " ".join(str(value or "").split()).strip()
    return text


def validate_prompt(data: dict) -> dict:
    prompt = _clean_prompt(data.get("prompt_en"))
    if not prompt:
        raise DeepSeekError("JSON 里缺少 prompt_en")
    words = prompt.split()
    if len(words) < 8:
        raise DeepSeekError(f"prompt_en 太短（{len(words)} 词）")
    if len(words) > 160:
        prompt = " ".join(words[:160])
    negative = _clean_prompt(data.get("negative_en"))
    rationale = _clean_prompt(data.get("rationale_zh"))
    if not rationale:
        raise DeepSeekError("JSON 里缺少 rationale_zh")
    return {"prompt_en": prompt, "negative_en": negative, "rationale_zh": rationale}


def build_messages(
    record: dict,
    style: str,
    style_cfg: dict,
    *,
    feedback: str | None = None,
    previous_prompt: str | None = None,
) -> tuple[str, str]:
    user = (
        f"Word: {record['word']}\n"
        f"Chinese meaning: {record.get('meaning_zh') or '(none)'}\n"
        f"English meaning: {record.get('meaning_en') or '(none)'}\n"
        f"Sample sentence (context only; never write any of it in the image): "
        f"{record.get('sentence') or '(none)'}\n"
        f"Word type: {record.get('pos') or 'unknown'}\n"
        f"Style: {style_cfg['brief']}\n\n"
        "Design one scene that a learner would immediately connect to this word and its mood. "
        "Vary the composition naturally; do not follow a fixed template."
    )
    if not record.get("meaning_zh") and not record.get("meaning_en") and not record.get("sentence"):
        user += (
            "\nNo dictionary gloss is available for this word. "
            "Infer its most common learner-friendly meaning, but do not invent a specific definition."
        )
    if feedback and previous_prompt:
        user += (
            "\n\nThe human reviewer rejected the previous attempt.\n"
            f"Previous prompt: {previous_prompt}\n"
            f"Reviewer feedback: {feedback}\n"
            "Rewrite a clearly different composition that fixes the feedback. "
            "Keep the word's meaning and mood and the hard rules. "
            "Return the same JSON object."
        )
    return SYSTEM_PROMPT, user


def generate_prompt(
    record: dict,
    style: str,
    style_cfg: dict,
    *,
    key_file: str | None = None,
    feedback: str | None = None,
    previous_prompt: str | None = None,
) -> dict:
    cfg = _config()["deepseek"]
    temperature = cfg.get("feedback_temperature", 0.5) if feedback else cfg.get("temperature", 0.7)
    system, user = build_messages(record, style, style_cfg, feedback=feedback, previous_prompt=previous_prompt)
    last: Exception | None = None
    for attempt in range(2):
        try:
            data = chat_json(system, user, temperature=temperature, key_file=key_file)
            return validate_prompt(data)
        except DeepSeekError as exc:
            last = exc
            message = str(exc)
            # 只在格式/JSON 类错误上重试；HTTP/key 错误直接抛出。
            if not any(token in message for token in ("JSON", "prompt_en", "rationale_zh", "空内容", "截断")):
                raise
            system = SYSTEM_PROMPT + "\n\nYour previous response was invalid. Return ONLY the required JSON object."
            time.sleep(1)
    raise last or DeepSeekError("提示词生成失败")


# ---------------------------------------------------------------- prompt store

def prompts_path(style: str) -> Path:
    return PROMPTS_DIR / f"{style}.json"


def load_prompts(style: str) -> dict:
    path = prompts_path(style)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    items = data.get("items") if isinstance(data, dict) else None
    if isinstance(items, dict):
        return items
    return data if isinstance(data, dict) else {}


def save_prompt(style: str, word: str, payload: dict, source: str) -> None:
    from .locks import FileLock, PROMPT_STORE_LOCK_PATH

    PROMPTS_DIR.mkdir(parents=True, exist_ok=True)
    with FileLock(PROMPT_STORE_LOCK_PATH):
        items = load_prompts(style)
        items[word] = {
            "prompt_en": payload["prompt_en"],
            "negative_en": payload.get("negative_en") or "",
            "rationale_zh": payload.get("rationale_zh") or "",
            "source": source,
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        }
        doc = {
            "model": _config()["deepseek"].get("model", "deepseek-chat"),
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "items": items,
        }
        write_json_atomic(prompts_path(style), doc)


def save_prompts_batch(style: str, payloads: dict[str, dict], source: str) -> None:
    """一次写入多条提示词；initial 不覆盖已有的 manual/feedback 条目。"""
    if not payloads:
        return
    from .locks import FileLock, PROMPT_STORE_LOCK_PATH

    PROMPTS_DIR.mkdir(parents=True, exist_ok=True)
    with FileLock(PROMPT_STORE_LOCK_PATH):
        items = load_prompts(style)
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        for word, payload in payloads.items():
            old = items.get(word) or {}
            if source == "initial" and old.get("source") in ("manual", "feedback"):
                continue
            items[word] = {
                "prompt_en": payload["prompt_en"],
                "negative_en": payload.get("negative_en") or "",
                "rationale_zh": payload.get("rationale_zh") or "",
                "source": source,
                "updated_at": stamp,
            }
        doc = {
            "model": _config()["deepseek"].get("model", "deepseek-chat"),
            "updated_at": stamp,
            "items": items,
        }
        write_json_atomic(prompts_path(style), doc)
