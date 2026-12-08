# Shopify 公开商品 JSON（单批）
填写必需的 `products_url`：指向已获准访问的公开 `/products.json` 或 `/collections/<handle>/products.json`，可带站点支持的页码及条数。HTML 集合页面、后台、登录价和受限集合不在范围内。
返回对象的 `products` 数组逐件交付。保留原有字段、嵌套变体及字符串价格，不计算库存或价格区间。空数组没有记录；HTML 不是有效 JSON。
**迁移：** 1.x 的 `collection_url` 是网页入口。本版不再遍历网页；把明确的 JSON 地址放进 `products_url`。每次只读所给页面，不承诺已取回全店。

**零条如何判读：** 候选启用对象数组契约。仅存在的空 `products` 数组是本页合法零条；缺键、类型不对、数组中混入非对象均整页报提取错误，不交付错误前的部分行。本页零条也不等于全店为空。

**发布依赖：** 此未签名候选须与支持 `extract.processor_options.collection_contract` 的主程序配套。旧版 1.3.0 会忽略这个选项；签名前应把 `compatible_core`（目录）及 `min_core_version`（模板）钉到首个实际包含实现的正式宿主版本，不要沿用旧范围。
