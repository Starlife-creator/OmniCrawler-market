# IETF 文档与 RFC

## 一句话简介
使用 IETF Datatracker 公开 API 采集 RFC 与草案的编号、标题、状态、工作组与发布日。

## 功能说明
- 采集源：`https://datatracker.ietf.org/api/v1/doc/document/?format=json&limit=N`
- 抽取字段：name、title、rev、states、wg、time、std_level、pages
- 分页：`limit` / `offset`，或跟随响应里的 `meta.next`
- 匿名可用，无需 key

## 适用场景
- 标准文档状态跟踪（draft → RFC）
- 工作组产出清点
- 协议版本演进监控

## 占位符说明
| 占位符 | 必填 | 说明 |
|---|---|---|
| limit | | 每页条数，默认 100 |

## 兼容性
- `min_core_version: >=0.15.0`
- `license: OmniCrawler-MIT`；API 行为依据 IETF Datatracker 文档；RFC 文本版权归 IETF Trust

## 限制
只覆盖 IETF 体系内的文档；**不下载 RFC 正文**，只取元数据。
状态字段是 Datatracker 的枚举值，含义见其文档，不在本模板内翻译
（避免翻译失真导致判据错位）。

## 使用方式
1. 在 GUI 模板市场安装（信任根验签通过）
2. 新建任务填写（可选）limit
3. 运行后 JSONL / CSV / XLSX 三种输出格式

## 离线样例

按 meta.next 分页，遇到空值结束，默认最多 20 页。

样例使用合成数据，可安装后离线试跑。
