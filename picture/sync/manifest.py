"""内容哈希清单：把「现在」冻结成基线，后期生成后和基线对比，只上传新增/修改的图。

子命令：
  build  扫描目录，写出 {相对路径: {sha256, size, mtime_ns}} 清单（size+mtime 没变时复用旧哈希）
  diff   对比两份清单，列出 added / modified / deleted；可选输出 JSON 和旧/新对比 HTML

旧版本归档：
  覆盖旧文件前，用 archive_to_old_store() 按内容哈希存到 <state>/old/<sha256><后缀>，
  这样 diff 的 HTML 能显示「旧图 vs 新图」。
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

SCHEMA = 1
CHUNK = 1 << 20


# ---------------------------------------------------------------- hashing / io

def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def same_content(a: Path, b: Path) -> bool:
    """按字节比较两个文件是否完全相同（先比大小）。"""
    try:
        if a.stat().st_size != b.stat().st_size:
            return False
        with open(a, "rb") as fa, open(b, "rb") as fb:
            while True:
                ba = fa.read(CHUNK)
                bb = fb.read(CHUNK)
                if ba != bb:
                    return False
                if not ba:
                    return True
    except OSError:
        return False


def write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def write_json_atomic(path: Path, data) -> None:
    write_text_atomic(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


# ---------------------------------------------------------------- old store

def state_dir_for(out_root: Path) -> Path:
    """assets/zhiyu/words/webp 和 .../png 共用 assets/zhiyu/words/.state。"""
    return out_root.parent / ".state"


def archive_to_old_store(path: Path, store_dir: Path) -> Path | None:
    """覆盖旧文件前，把它按内容哈希归档到 store_dir/<sha256><后缀>；已存在则跳过。"""
    if not path.is_file():
        return None
    sha = sha256_file(path)
    target = store_dir / f"{sha}{path.suffix.lower()}"
    if target.is_file():
        return target
    store_dir.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f"{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        shutil.copy2(path, tmp)
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return target


# ---------------------------------------------------------------- build

def _iter_files(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        for name in sorted(filenames):
            if name.startswith(".") or name.endswith(".tmp"):
                continue
            full = Path(dirpath) / name
            yield full.relative_to(root).as_posix(), full


def write_manifest(path: Path, manifest: dict) -> None:
    """一个文件一行的紧凑 JSON：既好读也不会膨胀成十几 MB 的缩进格式。"""
    files = manifest.get("files") or {}
    lines = [
        "{",
        f'  "schema": {manifest["schema"]},',
        f'  "root": {json.dumps(manifest["root"], ensure_ascii=False)},',
        f'  "built_at": {json.dumps(manifest["built_at"])},',
        '  "files": {',
    ]
    items = list(files.items())
    for index, (rel, entry) in enumerate(items):
        comma = "," if index + 1 < len(items) else ""
        body = json.dumps(entry, ensure_ascii=False, separators=(",", ":"))
        lines.append(f"    {json.dumps(rel, ensure_ascii=False)}: {body}{comma}")
    lines.append("  }")
    lines.append("}")
    write_text_atomic(path, "\n".join(lines) + "\n")


def load_manifest(path: Path | str) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema") != SCHEMA or not isinstance(data.get("files"), dict):
        raise SystemExit(f"不是有效的清单文件：{path}")
    return data


def _load_previous(cache_path: Path, root: Path) -> dict:
    if not cache_path.is_file():
        return {}
    try:
        prev = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(prev, dict) or prev.get("schema") != SCHEMA:
        return {}
    try:
        if Path(str(prev.get("root"))).resolve() != root.resolve():
            return {}
    except OSError:
        return {}
    files = prev.get("files")
    return files if isinstance(files, dict) else {}


def build_manifest(
    root: Path | str,
    out: Path | str,
    *,
    cache: Path | str | None = None,
    workers: int | None = None,
    log=print,
) -> dict:
    root = Path(root)
    out = Path(out)
    if not root.is_dir():
        raise SystemExit(f"目录不存在：{root}")
    cache_path = Path(cache) if cache else out
    prev_files = _load_previous(cache_path, root)
    workers = int(workers or min(8, os.cpu_count() or 4))

    started = time.time()
    entries: dict[str, dict] = {}
    todo: list[tuple[str, Path, int, int]] = []
    cached = 0
    for rel, full in _iter_files(root):
        try:
            st = full.stat()
        except OSError:
            continue
        prev = prev_files.get(rel)
        if (
            isinstance(prev, dict)
            and prev.get("sha256")
            and prev.get("size") == st.st_size
            and prev.get("mtime_ns") == st.st_mtime_ns
        ):
            entries[rel] = {
                "sha256": prev["sha256"],
                "size": st.st_size,
                "mtime_ns": st.st_mtime_ns,
            }
            cached += 1
        else:
            todo.append((rel, full, st.st_size, st.st_mtime_ns))

    hashed = 0
    if todo:
        def work(item: tuple[str, Path, int, int]):
            rel, full, size, mtime_ns = item
            return rel, {"sha256": sha256_file(full), "size": size, "mtime_ns": mtime_ns}

        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            for rel, entry in pool.map(work, todo):
                entries[rel] = entry
                hashed += 1
                if hashed % 2000 == 0 or hashed == len(todo):
                    log(f"[sync build] hashing {hashed}/{len(todo)} elapsed={time.time()-started:.1f}s")

    manifest = {
        "schema": SCHEMA,
        "root": str(root),
        "built_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "files": dict(sorted(entries.items())),
    }
    write_manifest(out, manifest)
    log(
        f"[sync build] files={len(entries)} hashed={hashed} cached={cached} "
        f"elapsed={time.time()-started:.1f}s out={out}"
    )
    return manifest


# ---------------------------------------------------------------- diff

def diff_manifests(base: dict, new: dict) -> dict:
    base_files = base.get("files") or {}
    new_files = new.get("files") or {}
    added = [p for p in sorted(new_files) if p not in base_files]
    deleted = [p for p in sorted(base_files) if p not in new_files]
    modified = []
    unchanged = 0
    for p in sorted(base_files):
        if p not in new_files:
            continue
        old_sha = base_files[p].get("sha256", "")
        new_sha = new_files[p].get("sha256", "")
        if old_sha != new_sha:
            modified.append({"path": p, "old_sha256": old_sha, "new_sha256": new_sha})
        else:
            unchanged += 1
    return {
        "base_root": base.get("root"),
        "new_root": new.get("root"),
        "added": added,
        "modified": modified,
        "deleted": deleted,
        "counts": {
            "added": len(added),
            "modified": len(modified),
            "deleted": len(deleted),
            "unchanged": unchanged,
            "base_total": len(base_files),
            "new_total": len(new_files),
        },
    }


def _stem(path: str) -> str:
    return Path(path).stem


def _group_changed(result: dict) -> list[dict]:
    """把文件级 diff 按词（stem）归并：一个词一条，方便看摘要和对比图。"""
    groups: dict[str, dict] = {}

    def add(stem: str, kind: str, path: str, old_sha: str | None = None, new_sha: str | None = None):
        group = groups.setdefault(stem, {"stem": stem, "kinds": set(), "files": []})
        group["kinds"].add(kind)
        group["files"].append({"kind": kind, "path": path, "old_sha256": old_sha, "new_sha256": new_sha})

    for item in result["modified"]:
        add(_stem(item["path"]), "modified", item["path"], item["old_sha256"], item["new_sha256"])
    for path in result["added"]:
        add(_stem(path), "added", path)
    for path in result["deleted"]:
        add(_stem(path), "deleted", path)

    out = []
    for stem in sorted(groups):
        group = groups[stem]
        group["kinds"] = sorted(group["kinds"])
        group["files"].sort(key=lambda f: f["path"])
        out.append(group)
    return out


# ---------------------------------------------------------------- html

_CSS = """
:root { color-scheme: light dark; --bg:#f6f7f9; --card:#fff; --line:#dfe3e8; --muted:#667085;
        --mod:#b54708; --add:#067647; --del:#b42318; }
@media (prefers-color-scheme: dark) {
  :root { --bg:#101318; --card:#171b22; --line:#2a303a; --muted:#98a2b3;
          --mod:#f79009; --add:#47cd89; --del:#f97066; }
}
* { box-sizing: border-box; }
body { margin: 0; padding: 24px; background: var(--bg); color: inherit;
       font: 14px/1.5 -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif; }
h1 { font-size: 20px; margin: 0 0 4px; }
.summary { color: var(--muted); margin-bottom: 20px; }
.summary b { color: inherit; }
.grid { display: grid; gap: 16px; grid-template-columns: repeat(auto-fill, minmax(340px, 1fr)); }
.card { background: var(--card); border: 1px solid var(--line); border-radius: 10px; padding: 12px; }
.head { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; }
.stem { font-weight: 600; font-size: 15px; overflow-wrap: anywhere; }
.tag { font-size: 12px; padding: 1px 8px; border-radius: 999px; border: 1px solid currentColor; }
.tag-modified { color: var(--mod); }
.tag-added { color: var(--add); }
.tag-deleted { color: var(--del); }
.pair { display: flex; gap: 10px; }
figure { flex: 1 1 0; margin: 0; min-width: 0; }
figure img { display: block; width: 100%; aspect-ratio: 1; object-fit: contain;
             background: repeating-conic-gradient(#0000 0% 25%, #8882 0% 50%) 50% / 16px 16px;
             border: 1px solid var(--line); border-radius: 6px; }
figure.single img { max-width: 60%; margin: 0 auto; }
figcaption { text-align: center; color: var(--muted); font-size: 12px; margin-top: 4px; }
.empty { aspect-ratio: 1; display: flex; align-items: center; justify-content: center;
         border: 1px dashed var(--line); border-radius: 6px; color: var(--muted); font-size: 12px;
         text-align: center; padding: 8px; }
.files { margin-top: 8px; color: var(--muted); font-size: 12px; overflow-wrap: anywhere; }
.truncated { margin-top: 16px; color: var(--muted); }
"""


def _find_old_store(new_root: Path | None) -> Path | None:
    if new_root is None:
        return None
    for candidate in (new_root / ".state" / "old", new_root.parent / ".state" / "old"):
        if candidate.is_dir():
            return candidate
    return None


def _pick_rep(group: dict) -> dict:
    """选一张代表图：优先 512 尺寸 webp，其次 png，否则按路径。"""

    def score(f: dict) -> tuple[int, str]:
        p = f["path"].lower()
        s = 0
        if "/512/" in f"/{p}":
            s += 2
        if p.endswith(".png"):
            s += 1
        return s, p

    return max(group["files"], key=score)


def render_html(
    result: dict,
    base: dict,
    new: dict,
    *,
    new_root: Path | None,
    old_store: Path | None,
    limit: int = 200,
    title: str = "图片对比",
) -> str:
    base_files = base.get("files") or {}
    new_files = new.get("files") or {}
    base_name = html.escape(str(base.get("built_at") or base.get("root") or "base"))
    new_name = html.escape(str(new.get("built_at") or new.get("root") or "new"))

    def old_uri(file_entry: dict) -> str | None:
        if old_store is None:
            return None
        old_sha = file_entry.get("old_sha256") or (base_files.get(file_entry["path"]) or {}).get("sha256")
        if not old_sha:
            return None
        suffix = Path(file_entry["path"]).suffix.lower()
        candidate = Path(old_store) / f"{old_sha}{suffix}"
        return candidate.resolve().as_uri() if candidate.is_file() else None

    def new_uri(file_entry: dict) -> str | None:
        if new_root is None:
            return None
        candidate = Path(new_root) / file_entry["path"]
        return candidate.resolve().as_uri() if candidate.is_file() else None

    def figure(uri: str | None, caption: str, missing: str = "无图") -> str:
        if uri:
            return (
                f'<figure><img src="{html.escape(uri, quote=True)}" loading="lazy" alt="{html.escape(caption)}">'
                f"<figcaption>{html.escape(caption)}</figcaption></figure>"
            )
        return f'<figure><div class="empty">{html.escape(missing)}</div><figcaption>{html.escape(caption)}</figcaption></figure>'

    groups = _group_changed(result)
    counts = result["counts"]
    shown = groups[: max(0, int(limit))] if limit else groups

    cards: list[str] = []
    for group in shown:
        rep = _pick_rep(group)
        stem = html.escape(group["stem"])
        kinds = set(group["kinds"])
        if "modified" in kinds:
            tag = '<span class="tag tag-modified">修改</span>'
            body = (
                '<div class="pair">'
                + figure(old_uri(rep), "旧", "旧图未归档（无 .state/old）")
                + figure(new_uri(rep), "新")
                + "</div>"
            )
        elif "added" in kinds:
            tag = '<span class="tag tag-added">新增</span>'
            body = '<div class="pair">' + figure(new_uri(rep), "新增") + "</div>"
        else:
            tag = '<span class="tag tag-deleted">删除</span>'
            body = '<div class="pair">' + figure(old_uri(rep), "已删除", "旧图未归档（无 .state/old）") + "</div>"
        files = "; ".join(
            f'{html.escape(f["path"])}'
            + (f' [{f["old_sha256"][:8]} → {f["new_sha256"][:8]}]' if f.get("new_sha256") else "")
            for f in group["files"]
        )
        cards.append(
            f'<div class="card"><div class="head"><span class="stem">{stem}</span>{tag}</div>'
            f"{body}<div class=\"files\">{files}</div></div>"
        )

    truncated = ""
    if len(shown) < len(groups):
        truncated = (
            f'<div class="truncated">仅显示前 {len(shown)} 个词；共 {len(groups)} 个词有变化，'
            f"可用 --limit 调大。</div>"
        )

    summary = (
        f'<b>{len(groups)}</b> 个词有变化：'
        f"修改 <b>{counts['modified']}</b> 个文件，"
        f"新增 <b>{counts['added']}</b> 个文件，"
        f"删除 <b>{counts['deleted']}</b> 个文件，"
        f"未变 <b>{counts['unchanged']}</b> 个文件"
    )

    return (
        "<!doctype html>\n<html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        f"<title>{html.escape(title)}</title><style>{_CSS}</style></head><body>"
        f"<h1>{html.escape(title)}</h1>"
        f'<div class="summary">旧：{base_name} → 新：{new_name}<br>{summary}</div>'
        f'<div class="grid">{"".join(cards)}</div>{truncated}'
        "</body></html>\n"
    )


# ---------------------------------------------------------------- cli

def _cmd_build(args: argparse.Namespace) -> int:
    build_manifest(args.root, args.out, cache=args.cache, workers=args.workers or None)
    return 0


def _cmd_diff(args: argparse.Namespace) -> int:
    base = load_manifest(args.base)
    new = load_manifest(args.new)
    result = diff_manifests(base, new)
    counts = result["counts"]
    groups = _group_changed(result)

    print(f"[sync diff] base={args.base}")
    print(f"[sync diff] new ={args.new}")
    print(
        f"[sync diff] added={counts['added']} modified={counts['modified']} "
        f"deleted={counts['deleted']} unchanged={counts['unchanged']} "
        f"changed_words={len(groups)}"
    )
    list_limit = max(0, int(args.list_limit))
    if groups and list_limit:
        names = [g["stem"] for g in groups[:list_limit]]
        more = f" …（共 {len(groups)} 个）" if len(groups) > list_limit else ""
        print(f"[sync diff] 变化的词：{', '.join(names)}{more}")

    if args.json_out:
        write_json_atomic(Path(args.json_out), result)
        print(f"[sync diff] json={args.json_out}")

    if args.html_out:
        new_root = Path(args.new_root) if args.new_root else (
            Path(new["root"]) if new.get("root") else None
        )
        old_store = Path(args.old_store) if args.old_store else _find_old_store(new_root)
        page = render_html(
            result,
            base,
            new,
            new_root=new_root,
            old_store=old_store,
            limit=args.limit,
            title=args.title,
        )
        write_text_atomic(Path(args.html_out), page)
        print(f"[sync diff] html={args.html_out} old_store={'有' if old_store else '无'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="sync",
        description="图片内容哈希清单：build 生成清单，diff 对比基线与当前（新增/修改/删除）",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    build = sub.add_parser("build", help="扫描目录，生成内容哈希清单")
    build.add_argument("--root", default="assets/zhiyu/words", help="图片根目录")
    build.add_argument("--out", default="assets/zhiyu/words/.state/manifest.json", help="清单输出路径")
    build.add_argument("--cache", help="复用哈希的旧清单；默认就是 --out 本身")
    build.add_argument("--workers", type=int, default=0, help="并发哈希线程数，默认最多 8")
    build.set_defaults(func=_cmd_build)

    diff = sub.add_parser("diff", help="对比两份清单：新增 / 修改 / 删除")
    diff.add_argument("base", help="基线清单（例如 .state/baseline-2026-12-22.json）")
    diff.add_argument("new", help="新清单（例如 .state/manifest.json）")
    diff.add_argument("--json", dest="json_out", help="差异 JSON 输出路径")
    diff.add_argument("--html", dest="html_out", help="旧/新对比 HTML 输出路径")
    diff.add_argument("--new-root", help="新图目录；默认取新清单里的 root")
    diff.add_argument("--old-store", help="旧版本归档目录；默认自动找 <root>/.state/old 或 <root>/../.state/old")
    diff.add_argument("--limit", type=int, default=200, help="HTML 最多显示多少个词，默认 200")
    diff.add_argument("--list-limit", type=int, default=50, help="终端最多列出多少个变化的词，默认 50")
    diff.add_argument("--title", default="图片对比", help="HTML 标题")
    diff.set_defaults(func=_cmd_diff)

    args = parser.parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
