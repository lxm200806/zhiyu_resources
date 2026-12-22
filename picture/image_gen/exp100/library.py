"""zhiyu 原生单元（kew-unit）→ 全局词库队列。

两个进程共用：
  - library prompts：只写提示词（DeepSeek）
  - library images：只出图（ComfyUI）+ 校对网页

每个单元是一个独立 run（lib-<style>-<book>-<unit>），约 20 个 item。
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

from image_gen.catalog import write_json_atomic
from sync.manifest import archive_to_old_store, same_content, state_dir_for

from . import ATTEMPTS_DIR, CHOSEN_STYLE_PATH, EXP100_ROOT, rel_to_exp100
from . import data, db, deepseek, engines
from .data import BOOK_FILES, ZHIYU_DIR

ZERO_PROGRESS = {
    "total": 0,
    "prompts_ready": 0,
    "prompts_error": 0,
    "images_ready": 0,
    "accepted": 0,
    "errors": 0,
    "generating": 0,
}
PROMPT_HEARTBEAT_KEY = "library_prompts_heartbeat"


def touch_prompt_heartbeat(conn) -> None:
    db.set_setting(conn, PROMPT_HEARTBEAT_KEY, db.now())


def prompts_active(conn, max_age: int = 180) -> bool:
    raw = db.get_setting(conn, PROMPT_HEARTBEAT_KEY)
    if not raw:
        return False
    try:
        stamp = datetime.fromisoformat(str(raw))
    except ValueError:
        return False
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - stamp).total_seconds() <= max_age


def chosen_style() -> str:
    try:
        payload = json.loads(CHOSEN_STYLE_PATH.read_text(encoding="utf-8"))
        style = str(payload.get("style") or "mixed")
    except (OSError, ValueError):
        style = "mixed"
    try:
        engines.style_cfg(style)
    except KeyError:
        style = "mixed"
    return style


def apply_prompt_store(conn, run_id: str) -> int:
    run = db.get_run(conn, run_id)
    if run is None:
        return 0
    store = deepseek.load_prompts(str(run["style"]))
    applied = 0
    for item in db.get_items(conn, run_id):
        if item.get("prompt_en") and item.get("prompt_status") == "ready":
            continue
        payload = store.get(item["word"])
        if not payload:
            continue
        db.set_item_prompt(
            conn,
            int(item["id"]),
            str(payload.get("prompt_en") or ""),
            str(payload.get("negative_en") or ""),
            str(payload.get("rationale_zh") or ""),
            str(payload.get("source") or "imported"),
        )
        applied += 1
    return applied


def eligible_items(conn, run_id: str, *, retry_errors: bool = False) -> list[dict]:
    out: list[dict] = []
    for item in db.get_items(conn, run_id):
        if item["prompt_status"] != "ready" or not item.get("prompt_en"):
            continue
        if item["status"] == "accepted":
            continue
        if db.latest_ready_attempt(conn, int(item["id"])):
            continue
        last = db.latest_attempt(conn, int(item["id"]))
        if last and last["status"] == "error" and not retry_errors:
            continue
        out.append(item)
    return out


def short_book(book_code: str) -> str:
    return str(book_code).removeprefix("zhiyu-")


def unit_key(book_code: str, unit_id: str) -> str:
    return f"{book_code}/{unit_id}"


def run_id_for(style: str, book_code: str, unit_id: str) -> str:
    return f"lib-{style}-{short_book(book_code)}-{unit_id}"


def load_units() -> list[dict]:
    """解析六本书；单元按 kew-unit 标签连续分组。"""
    units: list[dict] = []
    seen_words: set[str] = set()
    index = 0
    for filename in BOOK_FILES:
        path = ZHIYU_DIR / filename
        payload = json.loads(path.read_text(encoding="utf-8"))
        book_code = str(payload.get("code") or path.stem)
        level = str(payload.get("level") or short_book(book_code).upper())
        book_name = str(payload.get("name") or book_code)
        current: dict | None = None
        seen_units: set[str] = set()
        for entry in payload.get("words") or []:
            word = str((entry or {}).get("word") or "").strip()
            if not word:
                continue
            low = word.lower()
            if low in seen_words:
                raise ValueError(f"zhiyu 词表出现重复词：{word}")
            seen_words.add(low)
            tags = [str(t) for t in ((entry or {}).get("tags") or [])]
            unit_tag = next((t for t in tags if t.startswith("kew-unit:")), "")
            if not unit_tag:
                raise ValueError(f"{book_code}: {word} 缺少 kew-unit 标签")
            unit_id = unit_tag.split(":", 1)[1].strip()
            theme = next(
                (t.split(":", 1)[1].strip() for t in tags if t.startswith("theme:")),
                "uncategorized",
            )
            if current is None or current["unit_id"] != unit_id:
                if unit_id in seen_units:
                    raise ValueError(f"{book_code}: 单元 {unit_id} 不连续")
                seen_units.add(unit_id)
                current = {
                    "book_code": book_code,
                    "book_name": book_name,
                    "level": level,
                    "unit_id": unit_id,
                    "unit_key": unit_key(book_code, unit_id),
                    "unit_no": _unit_no(unit_id, index + 1),
                    "unit_index": index,
                    "theme": theme,
                    "words": [],
                    "word_count": 0,
                }
                units.append(current)
                index += 1
            current["words"].append(word)
            current["word_count"] = len(current["words"])
            if current["theme"] == "uncategorized" and theme != "uncategorized":
                current["theme"] = theme
    return units


def _unit_no(unit_id: str, fallback: int) -> int:
    digits = "".join(ch for ch in unit_id if ch.isdigit())
    return int(digits) if digits else fallback


def with_style(units: list[dict], style: str) -> list[dict]:
    out = []
    for u in units:
        row = dict(u)
        row["style"] = style
        row["run_id"] = run_id_for(style, u["book_code"], u["unit_id"])
        row["words_json"] = json.dumps(u["words"], ensure_ascii=False)
        out.append(row)
    return out


def sync_units(conn, style: str) -> list[dict]:
    units = with_style(load_units(), style)
    db.upsert_library_units(conn, units)
    return db.list_library_units(conn, style)


def select_units(
    units: list[dict],
    *,
    books: str | list[str] | None = None,
    start: str | None = None,
    end: str | None = None,
    limit: int = 0,
) -> list[dict]:
    selected = list(units)
    if books:
        wanted = books if isinstance(books, list) else str(books).split(",")
        wanted_set = {short_book(str(b).strip().lower()).removeprefix("zhiyu-") for b in wanted if str(b).strip()}
        selected = [u for u in selected if short_book(u["book_code"]).lower() in wanted_set]
    if start:
        keys = [u["unit_key"] for u in selected]
        if start not in keys:
            raise ValueError(f"找不到起始单元 {start}")
        selected = selected[keys.index(start):]
    if end:
        keys = [u["unit_key"] for u in selected]
        if end not in keys:
            raise ValueError(f"找不到结束单元 {end}")
        selected = selected[: keys.index(end) + 1]
    if limit:
        selected = selected[: int(limit)]
    return selected


def _source_path(book_code: str) -> Path:
    return ZHIYU_DIR / f"{book_code}.json"


def _run_config(style: str, unit: dict) -> dict:
    cfg = engines.config()
    sc = engines.style_cfg(style)
    return {
        "library": True,
        "unit_key": unit["unit_key"],
        "book": unit["book_code"],
        "book_name": unit.get("book_name") or "",
        "level": unit["level"],
        "unit": unit["unit_id"],
        "unit_index": int(unit["unit_index"]),
        "theme": unit.get("theme") or "",
        "styles": {style: {"label": sc.get("label"), "engine": sc.get("engine")}},
        "image": cfg.get("image") or {},
    }


def ensure_unit_run(conn, unit: dict) -> tuple[dict, list[dict]]:
    """建立/校验单元 run 和 items；两个进程都可以安全调用。"""
    style = str(unit["style"])
    run_id = str(unit["run_id"])
    words = json.loads(unit["words_json"]) if unit.get("words_json") else list(unit["words"])
    run = db.get_run(conn, run_id)
    if run is None:
        sc = engines.style_cfg(style)
        db.create_run(conn, run_id, "unit", style, str(_source_path(unit["book_code"])), _run_config(style, unit))
        records = data.build_records(words)
        entries = []
        for rec in records:
            row = dict(rec)
            row["level"] = unit["level"]
            row["theme"] = unit.get("theme") or "uncategorized"
            row["style"] = style
            row["engine"] = sc.get("engine") or "zimage"
            entries.append(row)
        db.add_items(conn, run_id, entries)
        apply_prompt_store(conn, run_id)
        run = db.get_run(conn, run_id)
    items = db.get_items(conn, run_id)
    actual = [str(it["word"]) for it in items]
    if actual != words:
        raise ValueError(
            f"单元 {unit['unit_key']} 的 run 内容与源词表不一致："
            f"run={len(actual)} source={len(words)}"
        )
    return run or {}, items


def unit_counts(conn, unit: dict) -> dict:
    items = db.get_items(conn, str(unit["run_id"]))
    out = dict(ZERO_PROGRESS)
    out["total"] = len(items)
    for item in items:
        if item.get("prompt_status") == "ready" and item.get("prompt_en"):
            out["prompts_ready"] += 1
        if item.get("prompt_status") == "error":
            out["prompts_error"] += 1
        if item.get("status") == "accepted":
            out["accepted"] += 1
        if item.get("status") == "error":
            out["errors"] += 1
        latest = db.latest_attempt(conn, int(item["id"]))
        if latest and latest.get("status") in ("queued", "generating"):
            out["generating"] += 1
        if db.latest_ready_attempt(conn, int(item["id"])):
            out["images_ready"] += 1
    return out


def refresh_unit_status(conn, unit: dict) -> dict:
    counts = unit_counts(conn, unit)
    total = counts["total"]
    if total and counts["prompts_ready"] >= total:
        p_status = "ready"
    elif counts["prompts_ready"] or counts["prompts_error"]:
        p_status = "partial"
    else:
        p_status = "pending"
    if total and counts["images_ready"] >= total:
        i_status = "ready"
    elif counts["images_ready"] or counts["generating"] or counts["errors"]:
        i_status = "partial"
    else:
        i_status = "pending"
    db.set_library_unit_prompt_status(conn, str(unit["style"]), str(unit["unit_key"]), p_status)
    db.set_library_unit_image_status(conn, str(unit["style"]), str(unit["unit_key"]), i_status)
    return counts


def units_payload(conn, style: str) -> list[dict]:
    units = db.list_library_units(conn, style)
    progress = db.library_progress(conn, style)
    out = []
    for u in units:
        row = {k: v for k, v in u.items() if k != "words_json"}
        p = progress.get(str(u["run_id"])) or dict(ZERO_PROGRESS)
        row.update(p)
        row["prompts_missing"] = max(0, p["total"] - p["prompts_ready"] - p["prompts_error"])
        row["images_missing"] = max(0, p["total"] - p["images_ready"])
        out.append(row)
    return out


def default_run_id(conn, style: str) -> str | None:
    units = db.list_library_units(conn, style)
    progress = db.library_progress(conn, style)
    if not units:
        return None
    for u in units:
        p = progress.get(str(u["run_id"])) or ZERO_PROGRESS
        if p["total"] and p["images_ready"] > 0 and p["accepted"] < p["total"]:
            return str(u["run_id"])
    for u in units:
        p = progress.get(str(u["run_id"])) or ZERO_PROGRESS
        if p["total"] and p["prompts_ready"] > 0:
            return str(u["run_id"])
    for u in units:
        if db.get_run(conn, str(u["run_id"])) is not None:
            return str(u["run_id"])
    return None


def _record_for_prompt(item: dict) -> dict:
    return {
        "word": item["word"],
        "meaning_zh": item.get("meaning_zh") or "",
        "meaning_en": item.get("meaning_en") or "",
        "sentence": item.get("sentence") or "",
        "pos": item.get("pos") or "",
        "theme": item.get("theme") or "",
    }


def generate_unit_prompts(
    conn,
    unit: dict,
    items: list[dict],
    *,
    key_file: str | None = None,
    retry_errors: bool = False,
    fail_fast: bool = False,
    log=print,
) -> dict:
    apply_prompt_store(conn, str(unit["run_id"]))
    touch_prompt_heartbeat(conn)
    ok = 0
    failed = 0
    batch: dict[str, dict] = {}
    for item in db.get_items(conn, str(unit["run_id"])):
        if item.get("prompt_status") == "ready" and item.get("prompt_en"):
            continue
        if item.get("prompt_status") == "error" and not retry_errors:
            failed += 1
            continue
        try:
            payload = deepseek.generate_prompt(
                _record_for_prompt(item),
                item["style"],
                engines.style_cfg(item["style"]),
                key_file=key_file,
            )
        except Exception as exc:  # noqa: BLE001
            failed += 1
            db.set_prompt_error(conn, int(item["id"]), str(exc))
            touch_prompt_heartbeat(conn)
            log(f"[library prompt] {unit['unit_key']:16s} {item['word']:20s} FAILED: {str(exc)[:300]}")
            if fail_fast:
                raise
            continue
        db.set_item_prompt(
            conn,
            int(item["id"]),
            payload["prompt_en"],
            payload.get("negative_en") or "",
            payload.get("rationale_zh") or "",
            "initial",
        )
        batch[item["word"]] = payload
        ok += 1
        touch_prompt_heartbeat(conn)
        log(f"[library prompt] {unit['unit_key']:16s} {item['word']:20s} ok")
    for item in db.get_items(conn, str(unit["run_id"])):
        if item.get("prompt_status") == "ready" and item.get("prompt_en"):
            batch.setdefault(
                item["word"],
                {
                    "prompt_en": item["prompt_en"],
                    "negative_en": item.get("negative_en") or "",
                    "rationale_zh": item.get("rationale_zh") or "",
                },
            )
    try:
        deepseek.save_prompts_batch(str(unit["style"]), batch, "initial")
    except Exception as exc:  # noqa: BLE001
        log(f"[library prompt] 提示词存档写入失败 {unit['unit_key']}: {exc}")
    counts = refresh_unit_status(conn, unit)
    touch_prompt_heartbeat(conn)
    log(f"[library prompt] {unit['unit_key']} prompts ok={ok} failed={failed} {counts}")
    return {"ok": ok, "failed": failed, "counts": counts}


def wait_for_prompts(conn, unit: dict, timeout: int, log=print) -> dict:
    started = time.monotonic()
    last_log = 0.0
    while True:
        counts = unit_counts(conn, unit)
        total = counts["total"]
        ready = counts["prompts_ready"]
        if total == 0 or ready >= total:
            return counts
        if timeout <= 0:
            return counts
        if not prompts_active(conn):
            log(
                f"[library images] 提示词进程未运行/已停止 {unit['unit_key']} "
                f"{ready}/{total}，先处理已就绪的词"
            )
            return counts
        now = time.monotonic()
        if now - started >= timeout:
            log(
                f"[library images] 等待提示词超时 {unit['unit_key']} "
                f"{ready}/{total}，先处理已就绪的词"
            )
            return counts
        if now - last_log >= 5:
            log(f"[library images] 等待提示词 {unit['unit_key']} {ready}/{total}")
            last_log = now
        time.sleep(2)


def _find_source_attempt(conn, item: dict) -> dict | None:
    rows = conn.execute(
        "SELECT a.*, i.word AS item_word, i.style AS item_style, r.run_id AS src_run "
        "FROM attempts a "
        "JOIN items i ON i.id=a.item_id "
        "JOIN runs r ON r.run_id=a.run_id "
        "WHERE i.word=? AND i.style=? AND a.status IN ('generated','accepted') "
        "AND a.image_rel IS NOT NULL AND a.item_id<>? "
        "ORDER BY CASE WHEN r.run_id='exp100-mixed' THEN 0 ELSE 1 END, "
        "CASE WHEN a.mode='reused' THEN 1 ELSE 0 END, a.id DESC LIMIT 10",
        (item["word"], item["style"], int(item["id"])),
    ).fetchall()
    for row in rows:
        src = EXP100_ROOT / str(row["image_rel"] or "")
        if src.is_file():
            return dict(row)
    return None


def reuse_existing_images(conn, unit: dict, items: list[dict], log=print) -> int:
    """把其他 run（优先 exp100-mixed）同词同风格的图复制成当前单元 attempt。"""
    reused = 0
    img_cfg = engines.config().get("image") or {}
    for item in items:
        if db.latest_ready_attempt(conn, int(item["id"])):
            continue
        if item.get("prompt_status") != "ready" or not item.get("prompt_en"):
            continue
        last = db.latest_attempt(conn, int(item["id"]))
        if last and last.get("status") in ("queued", "generating"):
            continue
        src_attempt = _find_source_attempt(conn, item)
        if src_attempt is None:
            continue
        final = engines.assemble_final_prompt(
            item["prompt_en"], item.get("negative_en") or "", item["style"]
        )
        try:
            attempt_id = db.create_attempt(
                conn,
                int(item["id"]),
                "reused",
                src_attempt.get("seed"),
                str(src_attempt.get("engine") or item["engine"]),
                int(src_attempt.get("width") or img_cfg.get("size") or 512),
                int(src_attempt.get("height") or img_cfg.get("size") or 512),
                item["prompt_en"],
                final,
                item.get("negative_en") or "",
                item.get("rationale_zh") or "",
                "",
            )
        except ValueError:
            continue
        attempt = db.get_attempt(conn, attempt_id)
        if attempt is None:
            continue
        filename = f'{item["stem"]}__a{int(attempt["attempt_no"]):02d}.png'
        dest_dir = ATTEMPTS_DIR / str(unit["run_id"]) / item["style"]
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / filename
        src = EXP100_ROOT / str(src_attempt["image_rel"])
        try:
            tmp = dest.with_name(dest.name + ".tmp")
            shutil.copy2(src, tmp)
            tmp.replace(dest)
        except OSError as exc:
            db.set_attempt_error(conn, attempt_id, f"reuse copy failed: {exc}")
            log(f"[library images] 复用失败 {item['word']}: {exc}")
            continue
        db.set_attempt_generated(conn, attempt_id, rel_to_exp100(dest), 0.0)
        reused += 1
        log(f"[library images] {unit['unit_key']:16s} {item['word']:20s} reused")
    return reused


def enqueue_unit_images(
    conn,
    unit: dict,
    *,
    enqueue,
    retry_errors: bool = False,
    log=print,
) -> list[int]:
    items = eligible_items(conn, str(unit["run_id"]), retry_errors=retry_errors)
    ids: list[int] = []
    for item in items:
        mode = "initial" if int(item.get("attempt_count") or 0) == 0 else "same_seed"
        try:
            attempt_id = engines.make_attempt(conn, item, mode)
        except Exception as exc:  # noqa: BLE001
            log(f"[library images] {unit['unit_key']:16s} {item['word']:20s} queue failed: {exc}")
            continue
        enqueue(attempt_id, 10)
        ids.append(attempt_id)
        log(f"[library images] {unit['unit_key']:16s} {item['word']:20s} queued a{int(item.get('attempt_count') or 0) + 1}")
    return ids


def wait_attempts(conn, attempt_ids: list[int], timeout: int = 6 * 3600, log=print) -> dict:
    pending = set(int(a) for a in attempt_ids)
    started = time.monotonic()
    last_log = 0.0
    while pending:
        for attempt_id in list(pending):
            attempt = db.get_attempt(conn, attempt_id)
            if attempt is None or attempt.get("status") not in ("queued", "generating"):
                pending.discard(attempt_id)
        if not pending:
            break
        now = time.monotonic()
        if timeout and now - started >= timeout:
            log(f"[library images] 出图等待超时，仍有 {len(pending)} 个任务")
            break
        if now - last_log >= 10:
            log(f"[library images] 出图进行中，剩余 {len(pending)}")
            last_log = now
        time.sleep(1)
    return {"pending": len(pending)}


def export_flat(
    conn,
    style: str,
    dest: Path,
    *,
    accepted_only: bool = False,
    limit: int = 0,
    log=print,
) -> dict:
    """平铺导出：一个词一张 PNG，文件名是 stem，不建子目录、不写 sidecar。

    accepted_only=False：每个词取最新一张生成/采用的图（所有原始图）。
    accepted_only=True ：只导出已经采用的图。

    增量：目标文件内容与源图相同就跳过；真要覆盖时先把旧文件按内容哈希
    归档到 <dest 上级>/.state/old/<sha256>.png（给 sync diff 的对比 HTML 用）。
    """
    if accepted_only:
        rows = conn.execute(
            "SELECT i.stem, i.word, i.accepted_rel AS image_rel "
            "FROM items i JOIN runs r ON r.run_id=i.run_id "
            "JOIN library_units u ON u.run_id=i.run_id AND u.style=r.style "
            "WHERE r.stage='unit' AND r.style=? AND i.status='accepted' "
            "AND i.accepted_rel IS NOT NULL "
            "ORDER BY u.unit_index, i.seq",
            (style,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT i.stem, i.word, a.image_rel AS image_rel "
            "FROM items i JOIN runs r ON r.run_id=i.run_id "
            "JOIN library_units u ON u.run_id=i.run_id AND u.style=r.style "
            "LEFT JOIN attempts a ON a.id = ("
            "  SELECT a2.id FROM attempts a2 WHERE a2.item_id=i.id "
            "  AND a2.status IN ('generated','accepted') AND a2.image_rel IS NOT NULL "
            "  ORDER BY a2.attempt_no DESC, a2.id DESC LIMIT 1) "
            "WHERE r.stage='unit' AND r.style=? "
            "ORDER BY u.unit_index, i.seq",
            (style,),
        ).fetchall()
    if limit:
        rows = rows[: int(limit)]
    dest.mkdir(parents=True, exist_ok=True)
    old_store = state_dir_for(dest) / "old"
    total = len(rows)
    written = 0
    updated = 0
    unchanged = 0
    missing = 0
    renamed = 0
    used: set[str] = set()
    for index, row in enumerate(rows, 1):
        rel = row["image_rel"]
        if not rel:
            missing += 1
            continue
        src = EXP100_ROOT / str(rel)
        if not src.is_file():
            missing += 1
            continue
        stem = str(row["stem"])
        name = stem
        suffix = 2
        while name in used:
            name = f"{stem}__{suffix}"
            suffix += 1
        if name != stem:
            renamed += 1
            log(f"[export-flat] 文件名重复，改用 {name}.png（原词 {row['word']}）")
        used.add(name)
        target = dest / f"{name}.png"
        try:
            if target.is_file():
                if same_content(src, target):
                    unchanged += 1
                else:
                    archive_to_old_store(target, old_store)
                    shutil.copy2(src, target)
                    updated += 1
            else:
                shutil.copy2(src, target)
                written += 1
        except OSError as exc:
            missing += 1
            log(f"[export-flat] 复制失败 {src} -> {target}: {exc}")
            continue
        if index == 1 or index % 1000 == 0 or index == total:
            log(
                f"[export-flat] {index}/{total} written={written} updated={updated} "
                f"unchanged={unchanged} missing={missing}"
            )
    return {
        "mode": "accepted" if accepted_only else "all",
        "items": total,
        "written": written,
        "updated": updated,
        "unchanged": unchanged,
        "missing": missing,
        "renamed": renamed,
        "dest": str(dest),
    }


def backup_sqlite(dest: Path) -> dict:
    """把 exp100.sqlite 做一份一致的快照（SQLite backup API，WAL 安全），用于备份/提交 Git。"""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    if tmp.exists():
        tmp.unlink()
    src = db.connect()
    try:
        dst = sqlite3.connect(tmp)
        try:
            src.backup(dst)
            integrity = dst.execute("PRAGMA integrity_check").fetchone()[0]
            counts = {
                "items": dst.execute("SELECT COUNT(*) FROM items").fetchone()[0],
                "attempts": dst.execute("SELECT COUNT(*) FROM attempts").fetchone()[0],
                "prompts_ready": dst.execute(
                    "SELECT COUNT(*) FROM items WHERE prompt_status='ready'"
                ).fetchone()[0],
            }
        finally:
            dst.close()
    finally:
        src.close()
    if integrity != "ok":
        raise ValueError(f"SQLite 快照校验失败：{integrity}")
    os.replace(tmp, dest)
    return {
        "dest": str(dest),
        "size": dest.stat().st_size,
        "integrity": integrity,
        **counts,
    }


def export_units(conn, style: str, dest: Path) -> dict:
    units = db.list_library_units(conn, style)
    dest.mkdir(parents=True, exist_ok=True)
    index = {"style": style, "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "units": {}}
    copied = 0
    for unit in units:
        items = db.get_items(conn, str(unit["run_id"]), status="accepted")
        if not items:
            continue
        unit_dir = dest / short_book(unit["book_code"]) / str(unit["unit_id"])
        unit_dir.mkdir(parents=True, exist_ok=True)
        entries = []
        for item in items:
            rel = item.get("accepted_rel")
            if not rel:
                continue
            src = EXP100_ROOT / str(rel)
            if not src.is_file():
                continue
            target = unit_dir / f'{item["stem"]}.png'
            shutil.copy2(src, target)
            sidecar = src.with_suffix(".json")
            if sidecar.is_file():
                shutil.copy2(sidecar, target.with_suffix(".json"))
            copied += 1
            entries.append(item["word"])
        if entries:
            index["units"][str(unit["unit_key"])] = {
                "book": unit["book_code"],
                "level": unit["level"],
                "unit": unit["unit_id"],
                "theme": unit.get("theme") or "",
                "words": entries,
            }
    write_json_atomic(dest / "index.json", index)
    return {"units": len(index["units"]), "images": copied, "dest": str(dest)}
