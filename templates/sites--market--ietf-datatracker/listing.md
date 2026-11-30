# IETF 文档与 RFC

使用 IETF Datatracker 公开 API 采集标准文档元数据。

## 数据源

`https://datatracker.ietf.org/api/v1/doc/document/?format=json&limit=N` 返回分页文档列表。

## 判据

- 只读公开 API，匿名可用；
- 只取元数据（编号/标题/状态/工作组/日期），**不下载 RFC 正文**；
- 分页用 API 自带的 `next` 链接语义，本模板单轮取一页。

## 限制

只覆盖 IETF 体系内的文档；不解析 RFC 正文的规范文本。
状态字段是 Datatracker 的枚举值，含义见其文档，不在本模板内翻译。
