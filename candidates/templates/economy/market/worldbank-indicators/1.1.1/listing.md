# 世界银行指标

## 一句话简介
使用世界银行开放数据 API 按国家与指标采集发展指标时间序列。

## 功能说明
- 采集源：`api.worldbank.org/v2/country/{country}/indicator/{indicator}`
- 返回**长度固定 2 的数组**：`[metadata, rows]`
- 字段：国家代码、年份、指标值、指标代码
- 免 key

## 适用场景
- 跨国发展指标对比（GDP / 人口 / 教育）
- 建立长时间序列
- 与其他经济数据源交叉验证

## 占位符说明
| 占位符 | 必填 | 说明 |
|---|---|---|
| country | ✓ | ISO3 国家代码，分号分隔多个；`all` 表示全部 |
| indicator | ✓ | 指标代码（如 `NY.GDP.MKTP.CD`） |

## 兼容性
- `min_core_version: >=0.15.0`
- `license: OmniCrawler-MIT`；世界银行开放数据 CC BY 4.0

## 限制
返回结构**最反直觉的一点**：`[metadata, rows]` —— 条目在 `$[1]`，
元数据（含总页数 `pages`）在 `$[0]`。
`value` 常为 **null**（该国该年无数据），**不要当成 0** —— 当成 0 会严重扭曲趋势。
分页要读 `$[0].pages` 后自行翻页，本模板单轮一页。

## 使用方式
1. 在 GUI 模板市场安装
2. 填写 country 与 indicator
3. 运行后 JSONL / CSV / XLSX 输出

## 使用范围与离线验收

- 指标值为 0 时交付 0、明确为 null 时保留 JSON null、源数据没有 value 时保持字段缺失。CSV/XLSX 空白不能替代 JSON 字段存在性检查。
- 内附可重复的合成正例（sample/fixture.json、body.txt、expected.json），仅验证内置处理器的离线输出，不证明网络、登录、分页或真实站点可用。
