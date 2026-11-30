# GTFS 公交静态数据

## 一句话简介
下载并解析 GTFS 静态包中的停靠站表（stops.txt）。

## 功能说明
- 采集源：各城市交通局提供的 GTFS zip（`source.kind: file`）
- 解析 `stops.txt`：stop_id / stop_name / stop_lat / stop_lon
- 字段名严格按 GTFS 规范

## 适用场景
- 建立城市公交站点底图
- 与实时到站数据关联（用 stop_id 对接）
- 跨城市站点数据对比

## 占位符说明
| 占位符 | 必填 | 说明 |
|---|---|---|
| feed_url | ✓ | GTFS 静态包 zip 地址 |

## 兼容性
- `min_core_version: >=0.15.0`
- `license: OmniCrawler-MIT`；各城市 GTFS 数据许可不同，**使用前请确认**

## 限制
GTFS 是 **zip 包**，内含多个 CSV（stops/routes/trips/stop_times）。
本模板只取 **stops**（与 routes 相关字段）—— `stop_times` 动辄数百万行，需单独处理。
各城市数据质量参差，**空坐标是常见的**，不是错误。
`location_type` 区分站点/站台/出入口，本模板不展开层级。

## 使用方式
1. 在 GUI 模板市场安装
2. 填写 feed_url
3. 运行后得到站点清单
