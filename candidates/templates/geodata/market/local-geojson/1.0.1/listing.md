# 本地 GeoJSON 要素清册

从本地 GeoJSON FeatureCollection 导出逐要素 JSONL。

每行的 `data.feature` 保存一条完整要素。字符串编号、数字编号、坐标数组及空几何保留原值。

## 使用范围与离线验收

- 内附可重复的合成正例（sample/fixture.json、body.txt、expected.json），仅验证内置处理器的离线输出，不证明网络、登录、分页或真实站点可用。
