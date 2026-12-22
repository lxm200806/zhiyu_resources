# zhiyu 全局词库：提示词 → 出图 → 人工校对 → 导出

本仓库只保留这一条流水线：

```text
zhiyu 六本词书
  → DeepSeek 按单元写提示词
  → 本地 ComfyUI 出图（Krea2 mixed）
  → 网页按单元人工校对（采用 / 重新生图 / 写反馈重生成）
  → 导出 PNG
```

## 目录

- [前置条件](#前置条件)
- [两条长期命令](#两条长期命令)
- [一键脚本](#一键脚本)
- [校对网页](#校对网页)
- [进度](#进度)
- [导出](#导出)
- [数据与目录](#数据与目录)
- [断点续跑与锁](#断点续跑与锁)
- [常见问题](#常见问题)

## 前置条件

1. **ComfyUI** 在 `http://127.0.0.1:8188` 运行，并已安装：
   - `krea2_turbo_fp8_scaled.safetensors`
   - `qwen3vl_4b_fp8_scaled.safetensors`
   - `qwen_image_vae.safetensors`
2. **DeepSeek key**，按顺序读取：
   - 环境变量 `DEEPSEEK_API_KEY`
   - `image_gen/out/deepseek_key.txt`
   - `image_gen/deepseek_key.txt`
3. 根目录数据：
   - `zhiyu/zhiyu-a1.json` … `zhiyu-c2.json`：6 本书，586 个单元、11,548 个词
   - `senses/a.json` … `z.json`：词义/例句补全
4. 在仓库根目录运行。Python 不需要额外依赖。

## 两条长期命令

提示词和出图是**两个独立进程**，共享 SQLite：

### 命令 A：提示词生产者（DeepSeek，不占 GPU）

```powershell
exp100.bat library prompts --style mixed
```

- 按 A1→A2→B1→B2→C1→C2 的单元顺序生成提示词。
- 可以跑在出图前面；已 ready 的单元会跳过。
- 只写提示词和 SQLite，不调用 ComfyUI。

### 命令 B：出图 + 校对网页（ComfyUI/GPU）

```powershell
exp100.bat library images --style mixed --serve --port 8766
```

- 从 A1 第 1 单元开始，一个单元一个单元推进。
- 只等当前单元的提示词；提示词进程没在跑时会先处理已就绪的词，不会死等。
- 每个单元完成后自动进入下一个；**不需要等人工校对完**。
- 默认同时启动校对网页 `http://127.0.0.1:8766/`。

停止：在对应窗口 `Ctrl+C`。重新运行同一命令会从断点继续。

## 一键脚本

| 脚本 | 作用 |
| --- | --- |
| `zhiyu_auto_prompts.sh` / `.bat` | 一键生成提示词 |
| `zhiyu_auto_images.sh` / `.bat` | 一键出图 + 校对网页 |
| `zhiyu_jiaodui_web.sh` / `.bat` | 打开校对网站；没运行时启动只校对模式 |
| `zhiyu_auto_export.sh` / `.bat` | 按书/单元导出已采用的图 |
| `zhiyu_images_export.sh` / `.bat` | 平铺导出所有原图 |
| `zhiyu_images_export_caiyong.sh` / `.bat` | 平铺导出已采用图 |

Windows 直接双击 `.bat`。Git Bash 里：

```bash
./zhiyu_auto_prompts.sh
./zhiyu_auto_images.sh
./zhiyu_jiaodui_web.sh
./zhiyu_auto_export.sh
./zhiyu_images_export.sh
./zhiyu_images_export_caiyong.sh
```

可选环境变量：

```bash
STYLE=mixed PORT=8766 DEST=assets/zhiyu_library ./zhiyu_auto_images.sh
PROGRESS_EVERY=10 ./zhiyu_auto_images.sh
NO_OPEN=1 ./zhiyu_jiaodui_web.sh
```

额外参数会传给底层命令，例如：

```bash
./zhiyu_auto_prompts.sh --books a1 --limit-units 2
```

## 校对网页

打开 `http://127.0.0.1:8766/`：

- 顶部下拉按 A1/A2/... 选择单元；上一/下一单元按钮。
- 单元进度：总词数、提示词数、有图数、已采用、错误。
- 右侧大图、attempt 历史、词义/例句、最终 prompt、rationale。
- 按钮：
  - **采用 (A)**：采用当前 attempt，自动跳到下一个词。
  - **重新生图 (S)**：同提示词换新 seed。
  - **写问题并重新生成**：填写哪里不好，DeepSeek 重写提示词后自动出图。
  - 保存/手动编辑作为辅助操作。
- 出图在后台继续，网页按单元加载，不一次性拉 11k 条。

## 进度

终端每 30 秒打印一行：

```text
[library] units=53/586 words=1046/11548 images=1046/11548 prompts=10808/11548 accepted=0 errors=0
```

随时查看：

```powershell
exp100.bat library progress --style mixed   # 单行总进度
exp100.bat library status --style mixed     # 详细进度 + 下一个单元
```

## 导出

### 平铺：一个词一张 PNG（最终交付形态）

```powershell
exp100.bat library export-flat --style mixed
exp100.bat library export-flat --style mixed --accepted-only
```

| 目录 | 内容 |
| --- | --- |
| `assets/zhiyu/words/png/` | 每个词最新一张生成/采用的图，11,548 张 |
| `assets/zhiyu/words/png_caiyong/` | 只放已采用的图 |

- 只写 PNG，不建子目录、不写 sidecar/manifest。
- 文件名用 stem（小写，空格/连字符/弯引号转下划线）。
- 空格/连字符/直弯引号造成的 11 组重复拼写，后出现的加 `__2`，例如：
  - `hold up` → `hold_up.png`
  - `hold-up` → `hold_up__2.png`
- 增量导出：目标 PNG 与源图字节相同就跳过；真要覆盖时先把旧 PNG 归档到
  `<dest 上级>/.state/old/<sha256>.png`，输出统计 `written / updated / unchanged / missing / renamed`。
- 删词不会自动删除旧文件；新旧对比与增量上传见 `sync/README.md`。

### 按书/单元导出

```powershell
exp100.bat library export --style mixed
```

输出到 `assets/zhiyu_library/<book>/<unit>/<stem>.png`，带 sidecar 和 `index.json`。

### WebP 多尺寸

PNG 已经导出到平铺目录后，可以再生成 512/256/128/64 四份 WebP：

```bash
./png2webp.sh              # assets/zhiyu/words/png → webp/{512,256,128,64}
./png2webp_caiyong.sh      # 已采用图 → webp_caiyong/{512,256,128,64}
```

说明见 `png2webp/README.md`。

### 备份数据库（Git）

`image_gen/out/` 被 `.gitignore` 忽略，SQLite 本身不在 Git 里。需要备份时先生成一份快照再提交：

```powershell
exp100.bat library backup          # → backup/exp100.sqlite（WAL 安全快照 + integrity_check）
git add backup/exp100.sqlite
git commit -m "Backup exp100 sqlite"
git push
```

- 快照用 SQLite backup API 生成，DB 开着 WAL 也能得到一致副本；包含全部提示词、seed、每次尝试记录。
- `prompts/*.json` 与 SQLite 里的提示词重复，不需要单独备份。
- 每次备份提交都会往 Git 历史追加约 39MB 的二进制，按需更新即可，不要频繁提交。

## 数据与目录

| 路径 | 内容 |
| --- | --- |
| `zhiyu/zhiyu-*.json` | 6 本源词书（不要和旧 `zhiyu.bat` 混淆，旧脚本已删除） |
| `senses/*.json` | 词典分片，补全词义/例句 |
| `image_gen/config/exp100.json` | DeepSeek、尺寸、风格、安全尾 |
| `image_gen/config/comfy.json` | ComfyUI 地址和 krea2/zimage 引擎 |
| `image_gen/config/workflow.krea2.api.json` | Krea2 工作流 |
| `image_gen/out/exp100/exp100.sqlite` | 单元、item、attempt、设置 |
| `backup/exp100.sqlite` | SQLite 快照（`library backup` 生成，Git 备份） |
| `image_gen/out/exp100/prompts/mixed.json` | 提示词存档（按 word） |
| `image_gen/out/exp100/attempts/lib-mixed-*/` | 所有单元尝试图 |
| `image_gen/out/exp100/accepted/lib-mixed-*/` | 已采用图 + sidecar + manifest |
| `assets/zhiyu/words/png/` | 平铺原图 |
| `assets/zhiyu/words/png_caiyong/` | 平铺已采用图 |
| `assets/zhiyu_library/` | 按书/单元导出 |

单元 = 一个独立 run：`lib-mixed-a1-u1`、`lib-mixed-a1-u2`……每个 run 约 20 个 item。

## 断点续跑与锁

- 提示词：已 ready 的跳过；失败可用 `--retry-errors` 重试。
- 出图：已有成功 attempt 的词跳过；中断的 attempt 在下次启动时标记 error，并自动补。
- 人工采用/重生成都写入 SQLite，重启不丢。
- 提示词进程锁：`image_gen/out/exp100/locks/producer.lock`，防止两个 prompts 同时跑。
- GPU 锁：`image_gen/out/exp100/gpu.lock`，同一时间只允许一个 images/serve 进程。
- 提示词存档写锁：`image_gen/out/exp100/prompts/.prompts.lock`。

## 常见问题

**ComfyUI 连不上**
先确认 `http://127.0.0.1:8188/system_stats` 可访问；否则 `library images` 会退出，提示词命令仍可单独跑。

**没有 NVIDIA GPU / 驱动**
本机 ComfyUI 需要 NVIDIA。没有时只能跑提示词和校对已有图，不能新出图。

**端口被占用**
`PORT=8767 ./zhiyu_auto_images.sh`，或 `exp100.bat library serve --port 8767`。

**只想校对，不出图**
```powershell
exp100.bat library serve --style mixed --port 8766
```
或双击 `zhiyu_jiaodui_web.bat`。它不会自动推进单元。

**提示词进程没在跑，出图会怎样**
`library images` 会先处理当前单元已就绪的词，不会无限等待。

**脚本和网页同时启动会不会重复**
不会。提示词脚本检测 producer 锁；出图脚本检测 GPU 锁；网页脚本检测端口。

**已采用数量很少**
生成完成不等于采用完成。`png_caiyong` 只包含点击过“采用”的图；继续校对后重跑 `zhiyu_images_export_caiyong` 更新。

## 当前状态

- 586/586 单元、11,548/11,548 张图、0 错误。
- 已采用 19 张。
- 后继续校对用 `zhiyu_jiaodui_web.bat`；导出用 `zhiyu_images_export_caiyong.bat`。
