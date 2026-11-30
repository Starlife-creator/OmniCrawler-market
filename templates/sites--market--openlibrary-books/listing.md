# Open Library 图书

使用 Open Library 公开 API 按主题检索图书。

## 数据源

`https://openlibrary.org/subjects/<subject>.json?limit=N` 返回该主题下的作品列表。

## 判据

- 只读公开 API，匿名可用、无需 key；
- 不抓书籍正文（绝大多数书本来就没有合法全文）；
- 封面链接原样保留，不下载图片。

## 限制

只覆盖 Open Library 已收录书目，**不是完整 ISBN 库**。
`cover_i` 为空表示该书无封面，不是错误。
