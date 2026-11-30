# Shopify 公开商品与集合

## 一句话简介
采集 Shopify 店铺的公开商品与集合页；使用公开数据接口，不碰商家后台。

## 功能说明
- 采集源：`/products.json`（Shopify 公开商品接口）与 `/collections/<handle>/products.json`
- 抽取字段：商品 id、标题、handle、价格区间、变体、库存状态、图片
- 分页：`page` 参数（每页上限 250）
- 只读，不提交任何写操作

## 适用场景
- 竞品价格与 SKU 结构跟踪
- 建立商品目录快照（配合 updates 段做变更检测）

## 占位符说明
| 占位符 | 必填 | 说明 |
|---|---|---|
| shop_url | ✓ | 店铺根地址，如 `https://shop.example.com` |
| collection_handle | | 集合 handle；留空则取全店商品 |

## 兼容性
- `min_core_version: >=0.11.1`
- license：模板 MIT；商品数据版权归商家

## 限制
**只采公开商品**：店铺若关闭了 `/products.json`（SaaS 后台可关），会返回 404，本模板如实失败。
不抓取需要登录的会员价、批发价，也不绕过任何访问控制。
价格是字符串原文，不做货币换算。

## 使用方式
1. 在 GUI 模板市场安装
2. 填写 shop_url 与（可选）collection_handle
3. 运行后输出 JSONL / CSV / XLSX
