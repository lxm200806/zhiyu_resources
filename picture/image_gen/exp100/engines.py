"""出图适配：Z-Image Turbo 与 Krea2 Turbo（直给提示词）。"""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path

from image_gen.catalog import load_json_config, write_json_atomic
from image_gen.comfy import default_server, load_engine, ping, run_job

from . import ACCEPTED_DIR, ATTEMPTS_DIR, EXP100_ROOT, rel_to_exp100
from . import db

_ENGINE_CACHE: dict[str, tuple[dict, dict]] = {}


def config() -> dict:
    return load_json_config("exp100.json")


def style_cfg(style: str) -> dict:
    styles = config().get("styles") or {}
    if style not in styles:
        raise KeyError(f"未知风格 {style}，可选 {list(styles)}")
    return styles[style]


def assemble_final_prompt(prompt_en: str, negative_en: str, style: str) -> str:
    cfg = config()
    sc = style_cfg(style)
    parts = [str(prompt_en).strip().rstrip(".")]
    tail = str(sc.get("tail") or "").strip().rstrip(".")
    if tail:
        parts.append(tail)
    safety = str(cfg.get("safety_tail") or "").strip().rstrip(".")
    if safety:
        parts.append(safety)
    if negative_en:
        parts.append("avoid: " + str(negative_en).strip().rstrip("."))
    return ", ".join(p for p in parts if p) + "."


def _engine_bundle(engine: str) -> tuple[dict, dict]:
    if engine not in _ENGINE_CACHE:
        _ENGINE_CACHE[engine] = load_engine(engine)
    return _ENGINE_CACHE[engine]


def _job(
    prompt: str,
    seed: int,
    width: int,
    height: int,
    filename: str,
    comfy_prefix: str,
    engine: str,
) -> dict:
    return {
        "key": filename,
        "lemma": filename,
        "prompt": prompt,
        "negative": "",
        "seed": int(seed),
        "width": int(width),
        "height": int(height),
        "filename": filename,
        "comfy_prefix": comfy_prefix,
        "engine": engine,
        "render": "noun_scene",
    }


def _run_engine(
    engine: str,
    prompt: str,
    seed: int,
    width: int,
    height: int,
    dest_dir: Path,
    filename: str,
    comfy_prefix: str,
    server: str,
    timeout: int,
) -> Path:
    workflow, mapping = _engine_bundle(engine)
    job = _job(prompt, seed, width, height, filename, comfy_prefix, engine)
    saved = run_job(job, workflow, mapping, dest_dir, server, timeout=timeout)
    if not saved:
        raise RuntimeError("ComfyUI 没有返回图片")
    return saved[0]


def generate_image(
    engine: str,
    prompt: str,
    seed: int,
    width: int,
    height: int,
    dest_dir: Path,
    filename: str,
    comfy_prefix: str,
    server: str | None = None,
    timeout: int | None = None,
) -> Path:
    server = server or default_server()
    img_cfg = config().get("image") or {}
    if timeout is None:
        key = "krea2_timeout" if engine == "krea2" else "zimage_timeout"
        timeout = int(img_cfg.get(key, 900))
    dest_dir.mkdir(parents=True, exist_ok=True)
    return _run_engine(engine, prompt, seed, width, height, dest_dir, filename, comfy_prefix, server, timeout)


def make_attempt(
    conn,
    item: dict,
    mode: str,
    *,
    prompt_en: str | None = None,
    negative_en: str | None = None,
    rationale_zh: str | None = None,
    feedback: str = "",
) -> int:
    prompt = (prompt_en if prompt_en is not None else item.get("prompt_en") or "").strip()
    if not prompt:
        raise ValueError(f"{item['word']} 还没有提示词")
    negative = (negative_en if negative_en is not None else item.get("negative_en") or "").strip()
    rationale = (rationale_zh if rationale_zh is not None else item.get("rationale_zh") or "").strip()
    final = assemble_final_prompt(prompt, negative, item["style"])
    size = int((config().get("image") or {}).get("size", 512))
    return db.create_attempt(
        conn,
        int(item["id"]),
        mode,
        None,
        item["engine"],
        size,
        size,
        prompt,
        final,
        negative,
        rationale,
        feedback,
    )


def run_attempt(conn, attempt_id: int, server: str | None = None, timeout: int | None = None) -> dict:
    attempt = db.get_attempt(conn, attempt_id)
    if attempt is None:
        raise ValueError(f"attempt {attempt_id} 不存在")
    item = db.get_item(conn, int(attempt["item_id"]))
    if item is None:
        raise ValueError(f"item {attempt['item_id']} 不存在")
    style = item["style"]
    dest_dir = ATTEMPTS_DIR / str(attempt["run_id"]) / style
    filename = f'{item["stem"]}__a{int(attempt["attempt_no"]):02d}.png'
    prefix = f'exp100/{attempt["run_id"]}/{item["stem"]}__a{int(attempt["attempt_no"]):02d}'
    db.set_attempt_generating(conn, attempt_id)
    started = time.time()
    try:
        path = generate_image(
            str(attempt["engine"]),
            str(attempt["prompt_final"] or ""),
            int(attempt["seed"] or 0),
            int(attempt["width"] or 512),
            int(attempt["height"] or 512),
            dest_dir,
            filename,
            prefix,
            server=server,
            timeout=timeout,
        )
        elapsed = round(time.time() - started, 1)
        image_rel = rel_to_exp100(path)
        db.set_attempt_generated(conn, attempt_id, image_rel, elapsed)
        return {"attempt_id": attempt_id, "image_rel": image_rel, "elapsed": elapsed}
    except Exception as exc:
        db.set_attempt_error(conn, attempt_id, str(exc))
        raise


def generate_items(
    conn,
    items: list[dict],
    *,
    server: str | None = None,
    fail_fast: bool = False,
    log=print,
) -> dict:
    """串行生成一批 item 的首个（或下一个）attempt；按引擎分组避免模型反复加载。"""
    order = {"krea2": 0, "zimage": 1}
    items = sorted(items, key=lambda it: (order.get(str(it.get("engine")), 9), int(it.get("seq") or 0)))
    ok = 0
    failed = 0
    for item in items:
        mode = "initial" if int(item.get("attempt_count") or 0) == 0 else "same_seed"
        try:
            attempt_id = make_attempt(conn, item, mode)
            result = run_attempt(conn, attempt_id, server=server)
            ok += 1
            log(
                f"[gen] {item['word']:14s} a{int(item.get('attempt_count') or 0):02d} "
                f"{result['elapsed']}s -> {result['image_rel']}"
            )
        except Exception as exc:  # noqa: BLE001
            failed += 1
            log(f"[gen] {item['word']:14s} FAILED: {str(exc)[:400]}")
            if fail_fast:
                raise
    return {"ok": ok, "failed": failed}


def ping_server(server: str | None = None) -> dict:
    return ping(server or default_server())


def set_prompt(
    conn,
    item: dict,
    prompt_en: str,
    negative_en: str,
    rationale_zh: str,
    source: str,
) -> None:
    from .deepseek import save_prompt

    db.set_item_prompt(conn, int(item["id"]), prompt_en, negative_en, rationale_zh, source)
    save_prompt(
        item["style"],
        item["word"],
        {"prompt_en": prompt_en, "negative_en": negative_en, "rationale_zh": rationale_zh},
        source,
    )


def accepted_targets(conn, item: dict) -> tuple[Path, Path]:
    """返回 (图片目标路径, manifest 路径)。单元 run 按 run_id 隔离。"""
    run = db.get_run(conn, str(item["run_id"]))
    if run and run["stage"] == "unit":
        base = ACCEPTED_DIR / str(item["run_id"]) / item["style"]
    else:
        base = ACCEPTED_DIR / item["style"]
    return base / f'{item["stem"]}.png', base / "manifest.json"


def accept_attempt_files(conn, item_id: int, attempt_id: int) -> dict:
    item = db.get_item(conn, item_id)
    attempt = db.get_attempt(conn, attempt_id)
    if item is None or attempt is None:
        raise ValueError("item 或 attempt 不存在")
    if attempt["item_id"] != item_id:
        raise ValueError("attempt 不属于该 item")
    if attempt["status"] not in ("generated", "accepted"):
        raise ValueError("attempt 还没有成功出图")
    src = EXP100_ROOT / str(attempt["image_rel"] or "")
    if not attempt["image_rel"] or not src.exists():
        raise ValueError("图片文件不存在")
    target, manifest_path = accepted_targets(conn, item)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    shutil.copy2(src, tmp)
    os.replace(tmp, target)

    accepted_rel = rel_to_exp100(target)
    accepted_at = db.now()
    meta = {
        "word": item["word"],
        "stem": item["stem"],
        "style": item["style"],
        "engine": item["engine"],
        "meaning_zh": item["meaning_zh"],
        "meaning_en": item["meaning_en"],
        "sentence": item["sentence"],
        "prompt_en": attempt["prompt_en"],
        "prompt_final": attempt["prompt_final"],
        "negative_en": attempt["negative_en"],
        "rationale_zh": attempt["rationale_zh"],
        "seed": attempt["seed"],
        "attempt_no": attempt["attempt_no"],
        "image": accepted_rel,
        "accepted_at": accepted_at,
    }
    write_json_atomic(target.with_suffix(".json"), meta)
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        manifest = {"items": {}}
    manifest.setdefault("items", {})[item["stem"]] = meta
    manifest["updated_at"] = accepted_at
    write_json_atomic(manifest_path, manifest)
    db.accept_attempt(conn, item_id, attempt_id, accepted_rel=accepted_rel)
    return meta
