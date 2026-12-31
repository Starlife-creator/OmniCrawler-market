# OpenAQ 空气质量监测站

使用 OpenAQ v3 /locations 查询监测站。模板的 country 参数填两位 ISO 国家代码，例如 JP。如果手上只有 OpenAQ 国家数字 ID，可在生成的任务中删除 source.params.iso 并写 source.params.countries_id。

首次使用需在本机凭据库中保存名为 openaq_api_key 的 API 密钥。任务配置内只有凭据引用。实时测量值需要另外调用测量端点。

## 使用范围与离线验收

- 按显式页码窗口 first_page…last_page 取监测站（每次最多 100 页，默认仅第 1 页），不把 meta.found 当成已经交付，不声称自动覆盖全部站点。
- 内附可重复的合成正例（sample/fixture.json、body.txt、expected.json），仅验证内置处理器的离线输出，不证明网络、登录、分页或真实站点可用。

## 领域时效声明

- `station_id`：7 天（604800 秒）；
- `name` 与 `country`：24 小时（86400 秒）。

这些时效描述站址登记信息的低频变化。主程序按已验证 200 观测时间计龄，304 或重跑不会延长时效。实时测量值不在本模板范围，仍需另行调用测量端点。
