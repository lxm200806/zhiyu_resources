# 全局词典（字母分片）

```text
senses/
  a.json
  b.json
  …
  z.json
  _.json   # 非 a–z 开头（若有）
```

日常通过 `loadGlobalSenses` / 校验脚本读写即可，不必手改多个文件。  
LLM 校验落盘只会重写变更过的字母分片。

## 补录词书独有词

全局图鉴直接读取本词典；所有词书里的有效词条都应补录到这里，词书独有的 OCR 碎片、标题和残句不收录。

```bash
cd server
npm run cidian:bique                 # LLM 分类缺失词，输出分类报告
npm run cidian:bique -- --write      # 对有效词条生成释义/音标/例句/主题/级别并写入分片
```

分类报告在 `server/tmp/zhiyu-missing-classification.json`，可在 `--write` 前人工调整。
