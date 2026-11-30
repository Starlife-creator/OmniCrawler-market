# Open Library 图书

## 一句话简介
使用 Open Library 公开 API 按主题检索图书，采集书名、作者、出版年、ISBN 与封面链接。

## 功能说明
- 采集源：`https://openlibrary.org/subjects/<subject>.json?limit=N`
- 抽取字段：key、title、authors、first_publish_year、edition_count、cover_i、subject
- 封面链接原样保留，不下载图片
- 匿名可用，无需 key

## 适用场景
- 按主题建立书单
- 书目元数据归档
- 与图书封面/ISBN 做关联

## 占位符说明
| 占位符 | 必填 | 说明 |
|---|---|---|
| subject | ✓ | 主题（英文小写，如 `science_fiction`） |
| limit | | 每页条数，默认 100 |

## 兼容性
- `min_core_version: >=0.15.0`
- `license: OmniCrawler-MIT`；API 行为依据 Open Library 文档；书目数据以 CC0 为主

## 限制
只覆盖 Open Library 已收录书目，**不是完整 ISBN 库**。
`cover_i` 为空表示该书无封面，**不是错误** —— 不要当成抽取失败。
不抓书籍正文（绝大多数书本来就没有合法全文）。

## 使用方式
1. 在 GUI 模板市场安装（信任根验签通过）
2. 新建任务填写 subject（可选 limit）
3. 运行后 JSONL / CSV / XLSX 三种输出格式
