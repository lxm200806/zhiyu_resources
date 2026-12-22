# 词卡生图：zhiyu 全局词库

本仓库只保留一条流水线：

```text
zhiyu 六本词书 → DeepSeek 提示词 → 本地 ComfyUI 出图 → 网页人工校对 → PNG 导出
```

完整说明见 **[exp100/README.md](exp100/README.md)**。

## 运行

两条长期命令（两个独立进程）：

```powershell
python -m image_gen.exp100 library prompts --style mixed
python -m image_gen.exp100 library images  --style mixed --serve --port 8766
```

或双击一键脚本：

| 脚本 | 作用 |
| --- | --- |
| `zhiyu_auto_prompts.bat/.sh` | 提示词 |
| `zhiyu_auto_images.bat/.sh` | 出图 + 校对网页 |
| `zhiyu_jiaodui_web.bat/.sh` | 只打开/启动校对网页 |
| `zhiyu_auto_export.bat/.sh` | 按书/单元导出已采用图 |
| `zhiyu_images_export.bat/.sh` | 平铺导出所有原图 |
| `zhiyu_images_export_caiyong.bat/.sh` | 平铺导出已采用图 |

## 查看进度

```powershell
python -m image_gen.exp100 library progress --style mixed
python -m image_gen.exp100 library status --style mixed
```

## 数据

- 词书：`zhiyu/zhiyu-a1.json` … `zhiyu-c2.json`（586 单元、11,548 词）
- 词典：`senses/a.json` … `z.json`
- 配置：`image_gen/config/exp100.json`、`comfy.json`、`workflow.krea2.*`
- 状态：`image_gen/out/exp100/exp100.sqlite`
- 提示词：`image_gen/out/exp100/prompts/mixed.json`
- 尝试图：`image_gen/out/exp100/attempts/lib-mixed-*/`
- 采用图：`image_gen/out/exp100/accepted/lib-mixed-*/`

## 最终图片

- 平铺原图：`assets/zhiyu/words/png/`（11,548 张）
- 平铺采用：`assets/zhiyu/words/png_caiyong/`（随校对增加）
- WebP 多尺寸：`assets/zhiyu/words/webp/{512,256,128,64}/`（`png2webp/`）
- 按书/单元：`assets/zhiyu_library/`

## 环境

- ComfyUI：`http://127.0.0.1:8188`，需要 Krea2 模型（NVIDIA GPU）
- DeepSeek key：`DEEPSEEK_API_KEY` 或 `image_gen/out/deepseek_key.txt` 或 `image_gen/deepseek_key.txt`
- 不需要额外 Python 依赖
