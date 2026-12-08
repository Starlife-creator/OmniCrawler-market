# DataCite DOI

## 一句话简介
使用 DataCite 公开 API 按资源类型与年份采集 DOI 元数据。

## 功能说明
- 采集源：`api.datacite.org/dois`
- 返回 **JSON:API 格式**：真正的字段在 `data[].attributes`
- 字段：DOI、标题数组、出版商、年份、许可列表
- 免 key（大规模建议加 `mailto`）

## 适用场景
- 按年份收集研究数据集 DOI
- 建立软件/数据集的引用清单
- 与 Zenodo 模板互补

## 占位符说明
| 占位符 | 必填 | 说明 |
|---|---|---|
| resource_type | | `dataset` / `software` / `text` 等，默认 dataset |
| year | ✓ | 发表年份 |

## 兼容性
- `min_core_version: >=0.15.0`
- `license: OmniCrawler-MIT`；DataCite 元数据 CC0

## 限制
`page[size]` **最大 1000**，超过会被服务端拒绝。
**JSON:API 格式**：`data[].id` 是 DOI，其余字段都在 `data[].attributes` ——
直接在 `data[].` 上取字段会全空。
`creators` 是数组（含 nameType / affiliation），不是单个字符串。
许可在 `rightsList`，各记录可能不同。

## 使用方式
1. 在 GUI 模板市场安装
2. 填写 year
3. 运行后 JSONL / CSV / XLSX 输出

## 使用范围与离线验收

- 页数预算包含首页；在协议终止或达到预算时停止。达到预算不表示已经取完整个结果集。
- 跟随响应中 links.next 的下页地址并保留 creators 对象数组及原顺序；不把首位作者冒充全部作者。
- 内附可重复的合成正例（sample/fixture.json、body.txt、expected.json），仅验证内置处理器的离线输出，不证明网络、登录、分页或真实站点可用。
