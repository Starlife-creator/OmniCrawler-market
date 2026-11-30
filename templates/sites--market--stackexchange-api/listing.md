# Stack Exchange 问答

## 一句话简介
使用 Stack Exchange 公开 API 按标签采集问题（标题、分数、回答数、是否已解决）。

## 功能说明
- 采集源：`api.stackexchange.com/2.3/questions`
- 字段：question_id、title、score、answer_count、is_answered
- 排序：`sort=activity`（可按 votes / creation 改）

## 适用场景
- 按技术标签跟踪社区热点问题
- 建立"高频问题"清单做文档选题
- 分析某个标签的活跃度

## 占位符说明
| 占位符 | 必填 | 说明 |
|---|---|---|
| tagged | ✓ | 标签，分号分隔多个（如 `python;pandas`） |
| pagesize | | 每页条数，默认 100（上限 100） |

## 兼容性
- `min_core_version: >=0.15.0`
- `license: OmniCrawler-MIT`；内容 CC BY-SA 4.0

## 限制
响应**默认 gzip**，客户端必须声明支持（本模板 `Accept-Encoding` 已带）。
未注册应用每日 **300 请求配额**；超额时返回 `quota_remaining: 0`
而**不是** 429 —— 必须检查这个字段，否则会以为"数据变少了"。
`is_answered` 是布尔值，不是字符串。

## 使用方式
1. 在 GUI 模板市场安装
2. 填写 tagged
3. 运行后 JSONL / CSV / XLSX 输出
