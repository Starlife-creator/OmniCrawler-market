# Shopify 公开商品 JSON（单批）
填写必需的 `products_url`：指向已获准访问的公开 `/products.json` 或 `/collections/<handle>/products.json`，可带站点支持的页码及条数。HTML 集合页面、后台、登录价和受限集合不在范围内。
返回对象的 `products` 数组逐件交付。保留原有字段、嵌套变体及字符串价格，不计算库存或价格区间。空数组没有记录；HTML 不是有效 JSON。
**迁移：** 1.x 的 `collection_url` 是网页入口。本版不再遍历网页；把明确的 JSON 地址放进 `products_url`。每次只读所给页面，不承诺已取回全店。

**零条如何判读：** 当前通用 JSON 处理器对 `{"products":[]}` 和根本没有 `products` 的 JSON 对象，都可能返回零条。交付零条不证明店铺没有商品；请先核对返回体的类型和键，再作统计。
