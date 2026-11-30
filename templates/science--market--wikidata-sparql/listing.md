# Wikidata SPARQL 查询

## 一句话简介
向 Wikidata Query Service 提交 SPARQL，采集结构化知识图谱结果。

## 功能说明
- 采集源：`https://query.wikidata.org/sparql?format=json&query=…`
- 抽取字段：`results.bindings` 的每一行（各变量都在行对象里）
- 免 key；结果据 CC0

## 适用场景
- 按关系抽取实体（"某类作品的全部作者"）
- 跨语言标签收集
- 与 Wikipedia 模板互补（那个取条目，这个取关系）

## 占位符说明
| 占位符 | 必填 | 说明 |
|---|---|---|
| sparql | ✓ | SPARQL 查询语句，**必须返回 JSON** |

## 兼容性
- `min_core_version: >=0.15.0`
- `license: OmniCrawler-MIT`；Wikidata 数据 CC0

## 限制
**服务端 60 秒查询超时**，复杂查询会被中止 —— 这不是模板限制。
不带 `format=json` 就没有 `results.bindings`。
请用 `LIMIT` 控制规模，并遵守 Wikimedia 的 User-Agent 与速率要求。

## 使用方式
1. 在 GUI 模板市场安装
2. 填写 sparql（建议先在 query.wikidata.org 上调通）
3. 运行后 JSONL / CSV / XLSX 输出
