# PubMed 文献检索

使用 NCBI ESearch 检索 PubMed，每条记录交付一个 PMID。

## 参数

- `term`：检索词（PubMed 语法，如 CRISPR[Title]）
- `retmax`：本次返回条数（最多 10000）

本模板采集一次 ESearch 响应中的 PMID。命中总数是响应级数据，标题、期刊和年份需通过 ESummary 获取。

## 离线样例

每个 PMID 一行，保留原字符串。搜索总数是响应级元数据。

样例使用合成数据，可安装后离线试跑。
