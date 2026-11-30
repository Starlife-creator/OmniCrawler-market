# OpenAQ 空气质量

## 一句话简介
使用 OpenAQ 公开 API 按国家采集空气质量监测站清单。

## 功能说明
- 采集源：`https://api.openaq.org/v3/locations`
- 抽取字段：station id、名称、国家代码
- 免 key 可访问有限公开端点

## 适用场景
- 建立监测站目录
- 再按 station id 拉取具体污染物测量值
- 区域空气质量监测网络清点

## 占位符说明
| 占位符 | 必填 | 说明 |
|---|---|---|
| country | ✓ | ISO 3166-1 alpha-2 国家代码（如 `CN`） |
| limit | | 每页条数，默认 100 |

## 兼容性
- `min_core_version: >=0.15.0`
- `license: OmniCrawler-MIT`；OpenAQ 数据开放许可，接口依据其文档

## 限制
OpenAQ v3 的**部分端点需要 API key**（免费申请）。
本模板取的是 **locations（监测站）**，不是 measurements —— 一轮一个站会变成 N 次请求，
故两步分开：先取站，再按站取值。
单位随污染物不同（µg/m³ / ppm），**原样保留不做换算**（换算需要分子量等上下文）。

## 使用方式
1. 在 GUI 模板市场安装
2. 填写 country
3. 运行后得到监测站清单
