# DBLP 论文检索

使用 DBLP 公开检索 API 按关键词采集计算机领域论文。

## 数据源

`https://dblp.org/search/publ/api?q=<query>&format=json&h=N` 返回 `result.hits.hit` 列表。

## 判据

- 只读公开 API，匿名可用；
- DBLP 是**书目**库，不提供全文下载 —— 本模板也不尝试抓 PDF；
- 作者字段在 JSON 里可能是对象或数组，交由通用 JSON 抽取处理。

## 限制

只覆盖计算机领域（DBLP 的收录范围就是 CS）。
不补全缺失 DOI（宁可留空，也不猜）。
