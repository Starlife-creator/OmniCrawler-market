# PubMed 文献检索

## 一句话简介
使用 NCBI E-utilities 按关键词检索 PubMed 生物医学文献，取 PMID 列表。

## 功能说明
- 采集源：`eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi`（`retmode=json`）
- 抽取字段：`esearchresult.idlist`（PMID 数组）、`count`（命中总数）
- 免 key

## 适用场景
- 按主题建立 PMID 清单，再批量取详情
- 跟踪新发表文献

## 占位符说明
| 占位符 | 必填 | 说明 |
|---|---|---|
| term | ✓ | 检索词，支持 PubMed 语法（如 `CRISPR[Title]`） |
| retmax | | 每页条数，默认 100（上限 10000） |

## 兼容性
- `min_core_version: >=0.15.0`
- `license: OmniCrawler-MIT`；PubMed 数据属 NLM，接口依据 NCBI 文档

## 限制
**esearch 只返回 PMID 列表**，不含标题/期刊 —— 那要再调 `esummary`。
本模板刻意只做第一步：一轮抓取里做两步会变成 N 次请求，且失败恢复困难。
NCBI 限速：无 key 3 请求/秒、有 key 10 请求/秒，请遵守 `delay_seconds`。

## 使用方式
1. 在 GUI 模板市场安装
2. 填写 term（可选 retmax）
3. 运行后得到 PMID 清单
