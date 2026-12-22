# sync：内容哈希清单（对比 + 增量上传基础）

把「现在」的图片冻结成**基线清单**，后期重新生成后和基线对比，知道哪些词/文件
新增、修改、删除了；上传 COS 时只传新增和修改的文件。

纯标准库，不需要额外依赖。

## 三层状态

| 文件 | 含义 | 何时写 |
| --- | --- | --- |
| `assets/zhiyu/words/.state/baseline-2026-12-22.json` | 冻结的基线（"现在生成的图片"） | 冻结时生成一次，之后不动 |
| `assets/zhiyu/words/.state/manifest.json` | 本地当前状态 | 每次新图导出/转换后重建 |
| `assets/zhiyu/words/.state/old/<sha256><后缀>` | 被覆盖前的旧版本归档 | `export-flat` / `png2webp` 覆盖旧文件前自动写入 |
| `uploaded.json`（后续） | COS 上已有内容 `key → sha256` | 每次上传成功后（接 COS 时再加） |

清单格式（一个文件一行，`files` 的 key 是相对 `--root` 的路径）：

```json
{
  "schema": 1,
  "root": "assets/zhiyu/words",
  "built_at": "2026-12-22T17:00:00+08:00",
  "files": {
    "webp/512/abandon.webp": {"sha256":"9f2c...","size":2345,"mtime_ns":1760000000000000000}
  }
}
```

- `.state/` 及隐藏文件不会进清单。
- `size + mtime_ns` 没变的文件复用上次的 sha256；只有新增/变化的文件才重新哈希。

## 用法（仓库根目录）

```bash
# 1. 生成清单（首次全量哈希；重复跑同一 --out 会复用缓存）
python -m sync build --root assets/zhiyu/words --out assets/zhiyu/words/.state/manifest.json

# 2. 后期重新生成后：重建清单，和基线对比
python -m sync build --root assets/zhiyu/words --out assets/zhiyu/words/.state/manifest.json
python -m sync diff \
  assets/zhiyu/words/.state/baseline-2026-12-22.json \
  assets/zhiyu/words/.state/manifest.json \
  --json assets/zhiyu/words/.state/diff.json \
  --html assets/zhiyu/words/.state/diff.html
```

`diff` 输出：

- 终端：`added / modified / deleted / unchanged` 文件数 + 变化的词列表。
- `--json`：文件级差异 `{added: [...], modified: [{path, old_sha256, new_sha256}], deleted: [...], counts}`。
- `--html`：按词归并的旧/新对比图；旧图从 `.state/old/` 按旧哈希查找（覆盖前由
  `export-flat` / `png2webp` 自动归档），新图从 `--new-root`（默认取新清单的 `root`）读。

常用参数：`--limit N`（HTML 最多显示多少个词，默认 200）、`--new-root`、`--old-store`、`--title`。

## 和现有流水线的配合

- `./zhiyu_images_export.sh`（`export-flat`）：目标 PNG 与源图字节相同就跳过；真要覆盖时先把旧 PNG
  归档到 `assets/zhiyu/words/.state/old/<sha256>.png`。
- `./png2webp.sh`（`convert.py`）：按词记录 `{源 PNG 哈希, mtime, 尺寸, 质量}` 到
  `.state/convert-<out名>.json`；源图和参数都没变就跳过（不读 PNG）；重新编码后字节相同不写盘；
  覆盖旧 WebP 前归档到 `.state/old/<sha256>.webp`。`--force` 全部重编，`--skip-existing` 保留旧行为。
- 后续接 COS：以上传清单 `manifest.json` 为准，和 `uploaded.json` 对比，只传 added + modified，
  上传成功一个更新一条；deleted 决定是否删 COS 对象。

## 注意事项

- 改了 WebP 的 `--quality` 或 `--sizes`，对应文件字节都会变 → diff 显示 modified → 会全部重新上传，这是正确的。
- 旧版本归档只增不删，体积约等于被覆盖的旧图；确认上传完成后可自行清理 `.state/old/`。
- 动过 `export-flat` / `png2webp` 的 `--dest` / `--out`，`.state` 仍取输出目录的上一级（`assets/zhiyu/words/.state`）。
