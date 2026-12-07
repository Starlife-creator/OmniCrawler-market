# Zenodo 开放科研记录

## 一句话简介
通过 Zenodo 公开 API 按关键词检索科研数据集与软件记录。

## 功能说明
- 采集源：`https://zenodo.org/api/records?q=…`
- 抽取字段：title、doi、publication_date、license、记录页地址
- 结构：记录在 `hits.hits`，总数在 `hits.total`
- 免 key（大规模建议申请 token，走 `secret://` 引用）

## 适用场景
- 按主题收集可复用数据集
- 建立 DOI 与许可清单
- 与 DataCite 模板互补（Zenodo 记录也注册 DOI，但元数据更全）

## 占位符说明
| 占位符 | 必填 | 说明 |
|---|---|---|
| query | ✓ | 检索词 |
| size | | 每页条数，默认 25 |

## 兼容性
- `min_core_version: >=0.15.0`
- `license: OmniCrawler-MIT`；Zenodo 元数据开放，文件本体许可随各记录

## 限制
**只取元数据，不下载数据集文件**（那些动辄几十 GB）。
`hits.total` 是总数、`hits.hits` 才是当前页 —— 两者含义不同。
许可在 `metadata.license.id`，各记录可能不同，**不要当成统一的**。

## 使用方式
1. 在 GUI 模板市场安装
2. 填写 query
3. 运行后 JSONL / CSV / XLSX 输出

## 离线样例

每个记录一行，检索词独立编码。缺日期或许可时留空。

样例使用合成数据，可安装后离线试跑。
