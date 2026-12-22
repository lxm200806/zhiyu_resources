"""exp100：zhiyu 全局词库（提示词 / 出图 / 校对 / 导出）。"""

from __future__ import annotations

import argparse
import sys
import threading
import time
from collections import Counter
from pathlib import Path

from . import ROOT
from . import db, deepseek, engines, library


def _library_style(raw: str | None) -> str:
    style = raw or library.chosen_style()
    engines.style_cfg(style)
    return style


def _print_library_status(conn, style: str) -> None:
    units = library.units_payload(conn, style)
    if not units:
        print("[library] 还没有单元，先运行 library init")
        return
    planned = sum(int(u.get("word_count") or 0) for u in units)
    total = sum(int(u.get("total") or 0) for u in units)
    prompt_ready = sum(int(u.get("prompts_ready") or 0) for u in units)
    images_ready = sum(int(u.get("images_ready") or 0) for u in units)
    accepted = sum(int(u.get("accepted") or 0) for u in units)
    errors = sum(int(u.get("errors") or 0) for u in units)
    p_stat = Counter(str(u.get("prompt_status")) for u in units)
    i_stat = Counter(str(u.get("image_status")) for u in units)
    print(f"[library] style={style} units={len(units)} planned_words={planned} items={total}")
    print(f"[library] prompts ready={prompt_ready}/{planned} units={dict(p_stat)}")
    print(f"[library] images ready={images_ready}/{planned} accepted={accepted} errors={errors} units={dict(i_stat)}")
    default = library.default_run_id(conn, style)
    if default:
        print(f"[library] review run={default}")
    for u in [u for u in units if u.get("image_status") != "ready"][:5]:
        print(
            f"[library] next {u['unit_key']} prompts={u['prompts_ready']}/{u['word_count']} "
            f"images={u['images_ready']}/{u['word_count']} status={u['image_status']}"
        )


def _select_library_units(conn, args: argparse.Namespace, style: str) -> list[dict]:
    units = library.sync_units(conn, style)
    return library.select_units(
        units,
        books=getattr(args, "books", None),
        start=getattr(args, "start_unit", None),
        end=getattr(args, "end_unit", None),
        limit=int(getattr(args, "limit_units", 0) or 0),
    )


# ---------------------------------------------------------------- library

def cmd_library_init(args: argparse.Namespace) -> None:
    conn = db.connect()
    try:
        style = _library_style(args.style)
        units = library.sync_units(conn, style)
        by_book = Counter(str(u["book_code"]) for u in units)
        words = Counter()
        for u in units:
            words[str(u["book_code"])] += int(u["word_count"])
        print(f"[library init] style={style} units={len(units)} words={sum(words.values())}")
        for book in by_book:
            print(f"  {book}: {by_book[book]} units, {words[book]} words")
    finally:
        conn.close()


def cmd_library_prompts(args: argparse.Namespace) -> None:
    from .locks import PRODUCER_LOCK_PATH, FileLock, LockBusy

    lock = FileLock(PRODUCER_LOCK_PATH, blocking=False)
    try:
        lock.acquire()
    except LockBusy as exc:
        raise SystemExit(f"已有 library prompts 进程在运行：{exc}")
    conn = db.connect()
    try:
        style = _library_style(args.style)
        units = _select_library_units(conn, args, style)
        print(f"[library prompts] style={style} units={len(units)}", flush=True)
        library.touch_prompt_heartbeat(conn)
        ok = 0
        failed = 0
        for index, unit in enumerate(units, 1):
            if unit.get("prompt_status") == "ready" and not args.retry_errors:
                print(f"[library prompts] {index}/{len(units)} {unit['unit_key']} 已 ready，跳过", flush=True)
                continue
            print(f"[library prompts] ---- {index}/{len(units)} {unit['unit_key']} ----", flush=True)
            _run, items = library.ensure_unit_run(conn, unit)
            result = library.generate_unit_prompts(
                conn,
                unit,
                items,
                key_file=args.key_file,
                retry_errors=args.retry_errors,
                fail_fast=args.fail_fast,
            )
            ok += int(result["ok"])
            failed += int(result["failed"])
            library.touch_prompt_heartbeat(conn)
        library.touch_prompt_heartbeat(conn)
        print(f"[library prompts] done ok={ok} failed={failed}", flush=True)
        _print_library_status(conn, style)
    finally:
        conn.close()
        lock.release()


def _process_library_unit(conn, unit: dict, *, worker, args: argparse.Namespace) -> dict:
    print(f"[library images] ---- {unit['unit_key']} ----", flush=True)
    _run, _items = library.ensure_unit_run(conn, unit)
    library.wait_for_prompts(conn, unit, int(args.prompt_wait))
    items = db.get_items(conn, str(unit["run_id"]))
    reused = library.reuse_existing_images(conn, unit, items)
    if reused:
        print(f"[library images] {unit['unit_key']} reused={reused}", flush=True)
    enqueue = lambda attempt_id, priority: worker.enqueue(attempt_id, priority)
    attempt_ids = library.enqueue_unit_images(
        conn,
        unit,
        enqueue=enqueue,
        retry_errors=bool(args.retry_errors),
    )
    if attempt_ids:
        library.wait_attempts(conn, attempt_ids)
    for _ in range(max(0, int(args.max_retries))):
        retry_ids = library.enqueue_unit_images(
            conn,
            unit,
            enqueue=enqueue,
            retry_errors=True,
        )
        if not retry_ids:
            break
        library.wait_attempts(conn, retry_ids)
    counts = library.refresh_unit_status(conn, unit)
    print(f"[library images] {unit['unit_key']} {counts}", flush=True)
    return counts


def cmd_library_images(args: argparse.Namespace) -> None:
    from image_gen.comfy import default_server

    from . import web
    from .locks import GPU_LOCK_PATH, FileLock, LockBusy

    lock = FileLock(GPU_LOCK_PATH, blocking=False)
    try:
        lock.acquire()
    except LockBusy as exc:
        raise SystemExit(str(exc))
    conn = db.connect()
    worker = None
    server = None
    try:
        style = _library_style(args.style)
        units = _select_library_units(conn, args, style)
        if not units:
            print("[library images] 没有匹配的单元", flush=True)
            return
        engines.ping_server(args.server)
        db.recover_stale(conn, [str(u["run_id"]) for u in units])
        if args.serve:
            library.ensure_unit_run(conn, units[0])
        worker = web.GenerationWorker(args.server or default_server())
        if args.serve:
            cfg = engines.config().get("server") or {}
            host = args.host or cfg.get("host") or "127.0.0.1"
            port = int(args.port or cfg.get("port") or 8766)
            server = web.create_library_server(
                host,
                port,
                style,
                worker=worker,
                open_browser=not args.no_browser,
            )
            threading.Thread(target=server.serve_forever, daemon=True).start()
        deferred: list[dict] = []
        print(f"[library images] style={style} units={len(units)}", flush=True)
        for index, unit in enumerate(units, 1):
            print(f"[library images] {index}/{len(units)}", flush=True)
            counts = _process_library_unit(conn, unit, worker=worker, args=args)
            if int(counts["images_ready"]) < int(counts["total"]):
                deferred.append(unit)
        if deferred:
            print(f"[library images] 第二轮 partial 单元：{len(deferred)}", flush=True)
            for unit in deferred:
                _process_library_unit(conn, unit, worker=worker, args=args)
        _print_library_status(conn, style)
        if server is not None:
            print("[library images] 单元循环结束；校对网页继续运行，Ctrl+C 退出", flush=True)
            while True:
                time.sleep(5)
    except KeyboardInterrupt:
        print("\n[library images] 已停止", flush=True)
    finally:
        if server is not None:
            try:
                server.shutdown()
            except Exception:
                pass
            server.server_close()
        if worker is not None:
            worker.stop()
        conn.close()
        lock.release()


def cmd_library_serve(args: argparse.Namespace) -> None:
    """只启动单元校对网页（含用户重生成 worker），不自动跑单元。"""
    from image_gen.comfy import default_server

    from . import web
    from .locks import GPU_LOCK_PATH, FileLock, LockBusy

    lock = FileLock(GPU_LOCK_PATH, blocking=False)
    try:
        lock.acquire()
    except LockBusy as exc:
        raise SystemExit(str(exc))
    conn = db.connect()
    worker = None
    server = None
    try:
        style = _library_style(args.style)
        units = library.sync_units(conn, style)
        if not units:
            raise SystemExit("没有 zhiyu 单元")
        library.ensure_unit_run(conn, units[0])
        db.recover_stale(conn, [str(u["run_id"]) for u in units])
        worker = web.GenerationWorker(args.server or default_server())
        cfg = engines.config().get("server") or {}
        host = args.host or cfg.get("host") or "127.0.0.1"
        port = int(args.port or cfg.get("port") or 8766)
        server = web.create_library_server(
            host,
            port,
            style,
            worker=worker,
            open_browser=not args.no_browser,
        )
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[library web] 已停止", flush=True)
    finally:
        if server is not None:
            server.server_close()
        if worker is not None:
            worker.stop()
        conn.close()
        lock.release()


def cmd_library_status(args: argparse.Namespace) -> None:
    conn = db.connect()
    try:
        style = _library_style(args.style)
        library.sync_units(conn, style)
        _print_library_status(conn, style)
    finally:
        conn.close()


def cmd_library_progress(args: argparse.Namespace) -> None:
    conn = db.connect()
    try:
        style = _library_style(args.style)
        units = library.units_payload(conn, style)
        planned = sum(int(u.get("word_count") or 0) for u in units)
        done_units = sum(1 for u in units if u.get("image_status") == "ready")
        prompts = sum(int(u.get("prompts_ready") or 0) for u in units)
        images = sum(int(u.get("images_ready") or 0) for u in units)
        accepted = sum(int(u.get("accepted") or 0) for u in units)
        errors = sum(int(u.get("errors") or 0) for u in units)
        print(
            f"[library] units={done_units}/{len(units)} "
            f"words={images}/{planned} images={images}/{planned} "
            f"prompts={prompts}/{planned} accepted={accepted} errors={errors}",
            flush=True,
        )
    finally:
        conn.close()


def cmd_library_export(args: argparse.Namespace) -> None:
    conn = db.connect()
    try:
        style = _library_style(args.style)
        dest = Path(args.dest) if args.dest else (ROOT / "assets" / "zhiyu_library")
        result = library.export_units(conn, style, dest)
        print(f"[library export] {result}")
    finally:
        conn.close()


def cmd_library_export_flat(args: argparse.Namespace) -> None:
    conn = db.connect()
    try:
        style = _library_style(args.style)
        if args.dest:
            dest = Path(args.dest)
        else:
            name = "png_caiyong" if args.accepted_only else "png"
            dest = ROOT / "assets" / "zhiyu" / "words" / name
        result = library.export_flat(
            conn,
            style,
            dest,
            accepted_only=bool(args.accepted_only),
            limit=int(args.limit or 0),
        )
        print(f"[library export-flat] {result}")
    finally:
        conn.close()


def cmd_library_backup(args: argparse.Namespace) -> None:
    dest = Path(args.dest) if args.dest else (ROOT / "backup" / "exp100.sqlite")
    result = library.backup_sqlite(dest)
    print(f"[library backup] {result}")


# ---------------------------------------------------------------- parser

def _add_library_filters(p: argparse.ArgumentParser) -> None:
    p.add_argument("--style", help="mixed / flat；默认取 chosen_style.json")
    p.add_argument("--books", help="限定书，如 a1,a2 或 zhiyu-a1,zhiyu-a2")
    p.add_argument("--start-unit", help="起始单元，如 zhiyu-a1/u1")
    p.add_argument("--end-unit", help="结束单元，如 zhiyu-b1/u42")
    p.add_argument("--limit-units", type=int, default=0, help="最多处理多少个单元，0 表示全部")


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="exp100",
        description="zhiyu 全局词库：DeepSeek 提示词 + 本地出图 + 人工校对",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("library", help="zhiyu 全局词库")
    lsub = p.add_subparsers(dest="library_cmd", required=True)

    q = lsub.add_parser("init", help="同步 6 本 zhiyu 书的单元表")
    q.add_argument("--style")
    q.set_defaults(func=cmd_library_init)

    q = lsub.add_parser("prompts", help="命令 A：按单元生成 DeepSeek 提示词")
    _add_library_filters(q)
    q.add_argument("--key-file")
    q.add_argument("--retry-errors", action="store_true", help="重试已标记 error 的提示词")
    q.add_argument("--fail-fast", action="store_true")
    q.set_defaults(func=cmd_library_prompts)

    q = lsub.add_parser("images", help="命令 B：按单元出图 + 校对网页")
    _add_library_filters(q)
    q.add_argument(
        "--serve",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="同时启动校对网页（默认开启；--no-serve 只出图）",
    )
    q.add_argument("--host")
    q.add_argument("--port", type=int)
    q.add_argument("--no-browser", action="store_true")
    q.add_argument("--server", help="ComfyUI 地址")
    q.add_argument("--prompt-wait", type=int, default=600, help="等当前单元提示词的秒数")
    q.add_argument("--retry-errors", action="store_true", help="初次挑选时也重试旧的 error 词")
    q.add_argument("--max-retries", type=int, default=1, help="单元内图片失败后的额外重试轮数")
    q.set_defaults(func=cmd_library_images)

    q = lsub.add_parser("serve", help="只启动单元校对网页（不自动出图）")
    q.add_argument("--style")
    q.add_argument("--host")
    q.add_argument("--port", type=int)
    q.add_argument("--no-browser", action="store_true")
    q.add_argument("--server", help="ComfyUI 地址；仅用户重生成时使用")
    q.set_defaults(func=cmd_library_serve)

    q = lsub.add_parser("status", help="查看单元/提示词/图片/采用进度")
    q.add_argument("--style")
    q.set_defaults(func=cmd_library_status)

    q = lsub.add_parser("progress", help="一行显示总体进度（脚本定时调用）")
    q.add_argument("--style")
    q.set_defaults(func=cmd_library_progress)

    q = lsub.add_parser("export", help="把已采用的单元图导出到 assets/zhiyu_library")
    q.add_argument("--style")
    q.add_argument("--dest")
    q.set_defaults(func=cmd_library_export)

    q = lsub.add_parser("export-flat", help="平铺导出 PNG：一个词一张，文件名是 stem")
    q.add_argument("--style")
    q.add_argument("--dest", help="默认 assets/zhiyu/words/png 或 png_caiyong")
    q.add_argument("--accepted-only", action="store_true", help="只导出已采用的图")
    q.add_argument("--limit", type=int, default=0, help="最多导出多少张，用于试跑")
    q.set_defaults(func=cmd_library_export_flat)

    q = lsub.add_parser("backup", help="把 exp100.sqlite 快照到 backup/exp100.sqlite（Git 备份用）")
    q.add_argument("--dest", help="快照输出路径，默认 backup/exp100.sqlite")
    q.set_defaults(func=cmd_library_backup)

    args = parser.parse_args()
    try:
        args.func(args)
    except deepseek.DeepSeekError as exc:
        print(f"[deepseek] {exc}", file=sys.stderr)
        raise SystemExit(1)
    except KeyboardInterrupt:
        print("\n[exp100] 已中断；重新运行同一命令可续跑。", file=sys.stderr)
        raise SystemExit(130)
    except ValueError as exc:
        print(f"[exp100] {exc}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
