# OpenAQ 空气质量监测站

使用 OpenAQ v3 /locations 查询监测站。模板的 country 参数填两位 ISO 国家代码，例如 JP。如果手上只有 OpenAQ 国家数字 ID，可在生成的任务中删除 source.params.iso 并写 source.params.countries_id。

首次使用需在本机凭据库中保存名为 openaq_api_key 的 API 密钥。任务配置内只有凭据引用。实时测量值需要另外调用测量端点。
