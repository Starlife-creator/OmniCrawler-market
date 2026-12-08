# WordPress 公开文章 REST API
填写 `site_url` 和可选的 `end_page`。从公开 posts 接口按页读取标题、正文 HTML、文章地址、站点本地发表/修改时间，以及响应实际提供的 slug、摘要 HTML、作者 ID、分类和标签 ID 数组。缺字段不补猜，也不把 ID 当人名。
`url`、`published_at`、`content_html` 等既有字段保留。另提供 `link` 与 `published_gmt` 供兼容的 Feed 导出器映射：后者仅取 WordPress 明确的 `date_gmt`，不把站点本地时间假定为 UTC。未提供 UTC 时间时，Feed 中不应虚构原始发表时间。内置 CSV/JSONL 与附加 Feed 独立验收。
