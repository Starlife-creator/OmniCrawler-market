# Europe PMC 文献检索

通过 Europe PMC 官方 REST API 检索生物医学与生命科学文献。返回标题、作者串、
期刊、年份、DOI、PMID、被引次数与是否开放获取。

## 为什么值得用

Europe PMC 聚合了 PubMed / PMC / Agricola / patents 等多个来源，**一个接口覆盖
几千万条记录**，且提供 `resultType=lite` 的轻量结果集（单页 1000 条也不大）。
做文献计量、领域盘点、综述初筛时，比逐个爬摘要页可靠得多。

## 翻页：游标，不是页码

Europe PMC 的分页是**游标式**：

    {"hitCount": 293920,
     "nextCursorMark": "AoIIQB8eyCg1NzAyODM5MA==",
     "resultList": {"result": [ ... ]}}

所以模板声明：

    source:
      pagination:
        type: cursor
        next_path: $.nextCursorMark
        parameter: cursorMark

起始请求带 `cursorMark=*`，之后每页把上一页的 `nextCursorMark` 替换进去。
**到底时响应里没有 `nextCursorMark`**，宿主按"没有下一页值"干净停止。

★ 游标值里可能含 `=` / `+` 等字符，宿主按 URL 参数编码，不需要你手工转义。

## 参数

| 占位符 | 默认 | 说明 |
|---|---|---|
| `query` | `"gene therapy" AND OPEN_ACCESS:Y` | 支持 `AND`/`OR` 与字段前缀（`TITLE:`、`AUTH:`、`PUB_YEAR:`…）|
| `page_size` | `100` | 单页条数，上限 1000 |
| `max_pages` | `10` | 总页数硬上限 |

## 已知限制

- 只取**元数据**（`resultType=lite`），不下载全文、不解析 XML 全文；
- 「被引次数」是 Europe PMC 侧统计，与 Web of Science / Scopus 口径不同；
- 检索式由用户提供，请遵守数据库的使用条款与礼貌抓取要求。

## 验证方式

```powershell
omnicrawler validate --config europepmc_literature.yaml
omnicrawler run --config europepmc_literature.yaml --max-pages 2
```

跑完看 `state.sqlite3` 的 `pagination_diagnostic`：`pagination_kind` 应为
`cursor`，`stop_reason` 在两页后翻完时是 `no_next_value`。

## 许可

Europe PMC 元数据按开放获取条款提供；文献正文版权归各自出版方。

## 使用范围与离线验收

- 页数预算包含首页；在协议终止或达到预算时停止。达到预算不表示已经取完整个结果集。
- 内附可重复的合成正例（sample/fixture.json、body.txt、expected.json），仅验证内置处理器的离线输出，不证明网络、登录、分页或真实站点可用。
