# Wikidata SELECT 结果行

提交 SPARQL SELECT，逐行交付 results.bindings 中的变量绑定。ASK 的布尔结果、CONSTRUCT/DESCRIBE 图结果不支持。

## 使用范围与离线验收

- 只有响应中明确存在预期的对象数组，才承认空集合。错误响应、字段缺失或类型错误均失败，不作为记录删除的证据。
- 内附可重复的合成正例（sample/fixture.json、body.txt、expected.json），仅验证内置处理器的离线输出，不证明网络、登录、分页或真实站点可用。
