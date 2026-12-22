# picture：单词 → 意境提示词 → 图片

zhiyu 单词的配图生成流水线：

```text
zhiyu 六本词书 + senses 词典
  → DeepSeek 生成意境提示词（prompt_en / negative_en / rationale）
  → 本地 ComfyUI 出图（krea2 mixed 风格）
  → 网页按单元人工校对（采用 / 重新生图 / 写反馈重生成）
  → 导出 PNG → 多尺寸 WebP → 内容哈希对比（只传新增/修改）
```

## 目录

| 路径 | 内容 |
| --- | --- |
| `image_gen/` | 主流水线（提示词 → 出图 → 校对 → 导出），详见 `image_gen/exp100/README.md` |
| `exp100.bat` | Windows 入口：`exp100.bat library ...` |
| `zhiyu_auto_*.sh/.bat` | 一键提示词 / 出图 / 校对网页 / 导出脚本 |
| `png2webp/` | PNG → 512/256/128/64 多尺寸 WebP（内容感知增量），见 `png2webp/README.md` |
| `sync/` | 内容哈希清单：冻结基线、对比新增/修改/删除（增量上传 COS 的基础），见 `sync/README.md` |
| `zhiyu/` | 六本词书（586 单元、11,548 词） |
| `senses/` | 词义/例句词典分片 |

## 运行

在 `picture/` 目录下执行。提示词和出图是两个独立进程，共享 SQLite，可以同时跑：

```powershell
# 命令 A：DeepSeek 写意境提示词（不占 GPU）
python -m image_gen.exp100 library prompts --style mixed

# 命令 B：ComfyUI 出图 + 校对网页
python -m image_gen.exp100 library images --style mixed --serve --port 8766
```

查看进度 / 导出：

```powershell
python -m image_gen.exp100 library progress --style mixed
python -m image_gen.exp100 library status --style mixed
python -m image_gen.exp100 library export-flat --style mixed
python -m image_gen.exp100 library export-flat --style mixed --accepted-only
```

一键脚本（Windows 直接双击 `.bat`，Git Bash 跑 `.sh`）：
`zhiyu_auto_prompts`、`zhiyu_auto_images`、`zhiyu_jiaodui_web`、`zhiyu_auto_export`、`zhiyu_images_export`、`zhiyu_images_export_caiyong`、`png2webp`、`png2webp_caiyong`。

## 数据与产物

- 输入：`zhiyu/zhiyu-a1.json` … `zhiyu-c2.json`（词书）、`senses/a.json` … `z.json`（词义/例句）
- 配置：`image_gen/config/exp100.json`（DeepSeek/风格）、`comfy.json`（ComfyUI/引擎）、`workflow.*.api.json`
- 状态：`image_gen/out/exp100/exp100.sqlite`（提示词、seed、每次尝试记录）
- 提示词存档：`image_gen/out/exp100/prompts/mixed.json`
- 输出图：`assets/zhiyu/words/png/`、`assets/zhiyu/words/webp/{512,256,128,64}/`
- 以上运行产物都本地生成，`.gitignore` 已忽略，不进 Git。

## 环境

- ComfyUI 在 `http://127.0.0.1:8188`，需要 krea2 模型（NVIDIA GPU）
- DeepSeek key：环境变量 `DEEPSEEK_API_KEY`，或 `image_gen/out/deepseek_key.txt`，或 `image_gen/deepseek_key.txt`
- Python 3：`image_gen` / `sync` 不需要第三方依赖；`png2webp` 需要 Pillow（见 `png2webp/requirements.txt`）
