# arXiv OAI-PMH 收割

## 一句话简介
使用 arXiv OAI-PMH 接口按日期窗口收割预印本元数据。

## 功能说明
- 采集源：`export.arxiv.org/oai2?verb=ListRecords&metadataPrefix=arXiv`
- 返回 **XML**，条目节点是 `record`
- 字段：OAI 标识、标题（元数据在 `metadata` 下）
- 免 key

## 适用场景
- 按时间窗收割新增预印本
- 建立学科预印本索引

## 占位符说明
| 占位符 | 必填 | 说明 |
|---|---|---|
| from_date | ✓ | 起始日期 `YYYY-MM-DD` |
| until_date | ✓ | 结束日期 `YYYY-MM-DD` |

## 兼容性
- `min_core_version: >=0.15.0`
- `license: OmniCrawler-MIT`；预印本元数据开放，正文版权归作者

## 限制
OAI-PMH **必须逐页跟随 `resumptionToken`**，本模板单轮只取一页 ——
深度收割请用 `updates` 段多轮跑。
两次请求之间必须间隔（arXiv 明确要求），不要高频轮询。
`metadataPrefix=arXiv` 给的是精简集；要完整作者/分类需换 `oai_dc` 或 `arXivRaw`。

## 使用方式
1. 在 GUI 模板市场安装
2. 填写起止日期
3. 运行后得到该窗口内的记录
