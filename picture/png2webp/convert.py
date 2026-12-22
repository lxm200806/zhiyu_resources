"""PNG → 多尺寸 WebP：默认 512/256/128/64 四份。

内容感知增量：
- 状态文件 <out 上级>/.state/convert-<out名>.json 记录每个词 {源 PNG 哈希, size/mtime, 尺寸, 质量}
- 源图与参数都没变、各尺寸都在 → 直接跳过，不读 PNG
- 重新编码后与现有 WebP 字节相同 → 不写盘（不算修改）
- 真要覆盖旧 WebP 前，旧文件按内容哈希归档到 <out 上级>/.state/old/<sha256>.webp
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sync.manifest import (  # noqa: E402  仓库根目录的 sync 包
    archive_to_old_store,
    sha256_bytes,
    sha256_file,
    state_dir_for,
    write_json_atomic,
)

DEFAULT_SIZES = (512, 256, 128, 64)
STATE_SCHEMA = 1


def _resolve(value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else ROOT / path


def _has_alpha(img: Image.Image) -> bool:
    return img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)


def _params_key(sizes: tuple[int, ...], quality: int) -> str:
    return f"{','.join(str(s) for s in sizes)}:{quality}"


def _encode_webp(base: Image.Image, size: int, quality: int) -> bytes:
    fitted = ImageOps.fit(
        base,
        (size, size),
        method=Image.Resampling.LANCZOS,
        centering=(0.5, 0.5),
    )
    buf = io.BytesIO()
    fitted.save(buf, format="WEBP", quality=quality, method=6)
    return buf.getvalue()


def _write_bytes_atomic(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def convert_one(
    src: Path,
    out_root: Path,
    sizes: tuple[int, ...],
    quality: int,
    *,
    entry: dict | None,
    force: bool,
    skip_existing: bool,
    old_store: Path,
) -> tuple[dict, dict | None]:
    """转换一个词；返回 (计数, 新的状态条目)。"""
    counts = {"written": 0, "updated": 0, "unchanged": 0, "skipped": 0}
    targets = [out_root / str(size) / f"{src.stem}.webp" for size in sizes]
    all_exist = all(t.is_file() for t in targets)
    if skip_existing and all_exist:
        # 旧 --skip-existing 行为：有文件就跳过，不校验内容
        counts["skipped"] += len(sizes)
        return counts, None

    st = src.stat()
    params = _params_key(sizes, quality)
    if (
        not force
        and all_exist
        and entry
        and entry.get("params") == params
        and entry.get("src_size") == st.st_size
        and entry.get("src_mtime_ns") == st.st_mtime_ns
        and entry.get("src_sha256")
    ):
        # stat 没变：直接跳过，不读 PNG
        counts["skipped"] += len(sizes)
        return counts, entry

    src_sha = sha256_file(src)
    new_entry = {
        "src_sha256": src_sha,
        "src_size": st.st_size,
        "src_mtime_ns": st.st_mtime_ns,
        "params": params,
    }
    if (
        not force
        and all_exist
        and entry
        and entry.get("params") == params
        and entry.get("src_sha256") == src_sha
    ):
        # 只是 mtime 变了，内容没变
        counts["skipped"] += len(sizes)
        return counts, new_entry

    with Image.open(src) as opened:
        opened.load()
        base = opened.convert("RGBA" if _has_alpha(opened) else "RGB")
        for size, target in zip(sizes, targets):
            data = _encode_webp(base, size, quality)
            existed = target.is_file()
            if (
                not force
                and existed
                and target.stat().st_size == len(data)
                and sha256_bytes(data) == sha256_file(target)
            ):
                # 字节完全相同：不写盘，也不算修改
                counts["unchanged"] += 1
                continue
            if existed:
                archive_to_old_store(target, old_store)
                _write_bytes_atomic(target, data)
                counts["updated"] += 1
            else:
                _write_bytes_atomic(target, data)
                counts["written"] += 1
    return counts, new_entry


def _state_path(out_root: Path, override: str | None) -> Path:
    if override:
        return _resolve(override)
    return state_dir_for(out_root) / f"convert-{out_root.name}.json"


def _load_state(path: Path) -> dict:
    if not path.is_file():
        return {"schema": STATE_SCHEMA, "files": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"schema": STATE_SCHEMA, "files": {}}
    if not isinstance(data, dict) or data.get("schema") != STATE_SCHEMA or not isinstance(data.get("files"), dict):
        return {"schema": STATE_SCHEMA, "files": {}}
    return data


def _save_state(path: Path, out_root: Path, files: dict) -> None:
    data = {
        "schema": STATE_SCHEMA,
        "out": str(out_root),
        "updated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "files": dict(sorted(files.items())),
    }
    write_json_atomic(path, data)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="把 PNG 批量转成多尺寸 WebP（默认 512/256/128/64，正方形裁切）"
    )
    parser.add_argument("--src", default="assets/zhiyu/words/png", help="源 PNG 目录")
    parser.add_argument("--out", default="assets/zhiyu/words/webp", help="输出根目录")
    parser.add_argument("--sizes", default="512,256,128,64", help="逗号分隔的边长")
    parser.add_argument("--quality", type=int, default=82, help="WebP 质量，默认 82")
    parser.add_argument("--workers", type=int, default=min(8, os.cpu_count() or 4))
    parser.add_argument("--skip-existing", action="store_true", help="旧行为：目标已存在就跳过（不校验内容）")
    parser.add_argument("--force", action="store_true", help="忽略增量状态，全部重新编码覆盖")
    parser.add_argument("--state-file", help="增量状态文件；默认 <out 上级>/.state/convert-<out名>.json")
    parser.add_argument("--limit", type=int, default=0, help="只处理前 N 张，用于试跑")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    src_dir = _resolve(args.src)
    out_root = _resolve(args.out)
    try:
        sizes = tuple(int(s.strip()) for s in args.sizes.split(",") if s.strip())
    except ValueError as exc:
        raise SystemExit(f"--sizes 格式错误：{exc}")
    if not sizes or any(s <= 0 for s in sizes):
        raise SystemExit("--sizes 必须包含正整数")
    if not src_dir.is_dir():
        raise SystemExit(f"源目录不存在：{src_dir}")

    files = sorted(src_dir.glob("*.png"))
    if args.limit:
        files = files[: int(args.limit)]
    if not files:
        raise SystemExit(f"{src_dir} 里没有 PNG")

    state_path = _state_path(out_root, args.state_file)
    old_store = state_dir_for(out_root) / "old"
    print(f"[png2webp] src={src_dir}")
    print(f"[png2webp] out={out_root}")
    print(f"[png2webp] state={state_path}")
    print(f"[png2webp] files={len(files)} sizes={sizes} quality={args.quality} workers={args.workers}")
    if args.dry_run:
        for p in files[:10]:
            print(p.name)
        return

    for size in sizes:
        (out_root / str(size)).mkdir(parents=True, exist_ok=True)

    state = _load_state(state_path)
    entries: dict = state["files"]
    if not args.limit:
        keep = {p.name for p in files}
        for stale in [k for k in entries if k not in keep]:
            del entries[stale]

    started = time.time()
    totals = {"written": 0, "updated": 0, "unchanged": 0, "skipped": 0}
    errors: list[tuple[Path, str]] = []

    def report(index: int, prefix: str) -> None:
        print(
            f"[png2webp] {prefix} {index}/{len(files)} written={totals['written']} "
            f"updated={totals['updated']} unchanged={totals['unchanged']} "
            f"skipped={totals['skipped']} errors={len(errors)} "
            f"elapsed={time.time()-started:.1f}s",
            flush=True,
        )

    with ThreadPoolExecutor(max_workers=max(1, int(args.workers))) as pool:
        futures = {
            pool.submit(
                convert_one,
                src,
                out_root,
                sizes,
                args.quality,
                entry=entries.get(src.name),
                force=args.force,
                skip_existing=args.skip_existing,
                old_store=old_store,
            ): src
            for src in files
        }
        for index, future in enumerate(as_completed(futures), 1):
            src = futures[future]
            try:
                counts, new_entry = future.result()
            except Exception as exc:  # noqa: BLE001
                errors.append((src, str(exc)))
                print(f"[png2webp] FAILED {src.name}: {exc}", flush=True)
            else:
                for key in totals:
                    totals[key] += counts[key]
                if new_entry is not None:
                    entries[src.name] = new_entry
            if index % 500 == 0 or index == len(files):
                report(index, "done" if index == len(files) else "progress")
                if index % 5000 == 0:
                    _save_state(state_path, out_root, entries)

    _save_state(state_path, out_root, entries)
    print(
        f"[png2webp] done files={len(files)} written={totals['written']} "
        f"updated={totals['updated']} unchanged={totals['unchanged']} "
        f"skipped={totals['skipped']} errors={len(errors)} elapsed={time.time()-started:.1f}s"
    )
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
