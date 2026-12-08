# USGS 地震目录

## 一句话简介
使用 USGS 公开地震目录 API 按时间窗与震级采集地震事件（GeoJSON）。

## 功能说明
- 采集源：`earthquake.usgs.gov/fdsnws/event/1/query?format=geojson`
- 返回 **GeoJSON**，条目在 `features`
- 字段：震级、地点、发震时刻（毫秒时间戳）、事件编号
- 免 key

## 适用场景
- 按区域与震级筛选事件
- 建立地震事件时间线
- 与地理数据做空间关联（坐标在 `geometry.coordinates`，**经度在前**）

## 占位符说明
| 占位符 | 必填 | 说明 |
|---|---|---|
| start_time | ✓ | 起始日期 `YYYY-MM-DD` |
| min_magnitude | | 最小震级，默认 4.5 |

## 兼容性
- `min_core_version: >=0.15.0`
- `license: OmniCrawler-MIT`；USGS 数据属公有领域

## 限制
`mag` **可能为 null**（未测定），**不要当成 0** —— 那会把小震混进统计。
坐标顺序是 **经度, 纬度, 深度**（GeoJSON 约定），不是纬度在前。
时间 `properties.time` 是**毫秒**时间戳，不是秒。

## 使用方式
1. 在 GUI 模板市场安装
2. 填写 start_time（可选 min_magnitude）
3. 运行后 JSONL / CSV / XLSX 输出

## 离线样例

逐事件交付。未测定震级在数据列留空，并保留原响应的 null 证据。坐标顺序为经度、纬度、深度。

样例使用合成数据，可安装后离线试跑。

字段 `magnitude`：上游明确返回 null 时，JSONL 和 SQLite JSON 原样保留 null；上游未提供该字段时不输出该键。此版本需要 OmniCrawler 1.3.2 或以上。
