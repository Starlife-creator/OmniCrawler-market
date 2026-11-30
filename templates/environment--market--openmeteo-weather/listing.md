# Open-Meteo 天气预报

## 一句话简介
使用 Open-Meteo 免费 API 按经纬度采集逐时天气（温度、降水、风速）。

## 功能说明
- 采集源：`api.open-meteo.com/v1/forecast`
- 逐时字段：`temperature_2m` / `precipitation` / `wind_speed_10m`
- 免 key；返回 **列式结构**

## 适用场景
- 按地点建立天气预报快照
- 与采集任务的时间对齐（判断某日天气是否影响数据）
- 批量地点对比（API 支持一次多个坐标）

## 占位符说明
| 占位符 | 必填 | 说明 |
|---|---|---|
| latitude | ✓ | 纬度 |
| longitude | ✓ | 经度 |
| past_days | | 回溯天数，默认 1 |

## 兼容性
- `min_core_version: >=0.15.0`
- `license: OmniCrawler-MIT`；Open-Meteo 数据 CC BY 4.0，需署名

## 限制
返回是**列式**：`hourly.time` 与 `hourly.temperature_2m` 是**平行数组**，
不是每行一个对象 —— 按行取用前需要 zip。
**有每日调用配额**（按请求数），批量请合并经纬度。
预报不是观测：历史精确值要走 `archive` 端点，本模板用的是 `forecast`。

## 使用方式
1. 在 GUI 模板市场安装
2. 填写经纬度
3. 运行后 JSONL / CSV / XLSX 输出
