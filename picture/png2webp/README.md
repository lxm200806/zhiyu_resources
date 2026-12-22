# png2webp：PNG → 多尺寸 WebP

把 `assets/zhiyu/words/png/` 里的 PNG 转成 **512 / 256 / 128 / 64** 四份 WebP：

```text
assets/zhiyu/words/webp/
├── 512/<word>.webp
├── 256/<word>.webp
├── 128/<word>.webp
└── 64/<word>.webp
```

- 图片按正方形居中裁切，保持现有词卡构图。
- 保留透明通道。
- WebP 默认质量 82。
- 内容感知增量：源 PNG 和参数（尺寸/质量）都没变就跳过，不读 PNG、不写盘；
  状态存在 `<输出目录上一级>/.state/convert-<输出目录名>.json`。
- 真要覆盖旧 WebP 前，旧文件按内容哈希归档到 `<输出目录上一级>/.state/old/<sha256>.webp`
  （给 `sync diff` 的旧/新对比 HTML 用）。
- 使用 Pillow；本机 Python 已安装。

## 增量转换

默认就是增量模式：

```bash
./png2webp.sh
```

- 每个词记录 `{源 PNG sha256, size, mtime, 尺寸, 质量}`；stat 没变直接跳过。
- 源图变了（哈希不同）才重新编码；重新编码后与现有 WebP 字节相同则不写盘
  （所以「PNG 没变 → WebP 没变 → 上传时不算修改」）。
- 改了 `--quality` 或 `--sizes`，对应文件会重新编码覆盖（字节都会变，属于正常修改）。
- 想全部重编：加 `--force`。
- 想只看清单差异：用 `sync`（见 `sync/README.md`）。

## 用法

```bash
python png2webp/convert.py
```

或一键脚本：

```bash
./png2webp.sh
```

Windows 双击 `png2webp.bat`。

已采用的图（`png_caiyong`）单独一套输出：

```bash
./png2webp_caiyong.sh
```

输出到：

```text
assets/zhiyu/words/webp_caiyong/{512,256,128,64}/
```

## 参数

```bash
python png2webp/convert.py \
  --src assets/zhiyu/words/png \
  --out assets/zhiyu/words/webp \
  --sizes 512,256,128,64 \
  --quality 82 \
  --workers 8
```

- `--src` / `--out`：源目录、输出根目录。
- `--sizes`：边长列表，逗号分隔。
- `--quality`：WebP 质量，默认 82。
- `--workers`：并发数，默认最多 8。
- `--skip-existing`：旧行为，目标文件已存在就跳过（不校验内容）。
- `--force`：忽略增量状态，全部重新编码覆盖。
- `--state-file`：增量状态文件路径；默认 `<输出目录上一级>/.state/convert-<输出目录名>.json`。
- `--limit N`：只处理前 N 张，用于试跑。
- `--dry-run`：只列出源文件。

脚本环境变量：

```bash
SRC=assets/zhiyu/words/png OUT=assets/zhiyu/words/webp SIZES=512,256,128,64 \
  QUALITY=82 WORKERS=8 ./png2webp.sh
```

## 结果检查

每个尺寸目录应该和源目录的 PNG 数量一致：

```text
png/            11548
webp/512/       11548
webp/256/       11548
webp/128/       11548
webp/64/        11548
```
