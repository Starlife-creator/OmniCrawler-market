# OpenAlex 学术目录

填写检索词 query，运行前在宿主配置命名凭据 `openalex_api_key`。模板通过 `secret://openalex_api_key` 引用凭据。交付包含作品编号、标题、DOI、年份及引用数等字段。 OpenAlex 的匿名基础查询、额度和分页条件见 [官方鉴权说明](https://help.openalex.org/api/authentication/)。

## 使用范围与离线验收

- 页数预算包含首页；在协议终止或达到预算时停止。达到预算不表示已经取完整个结果集。
- 从 cursor=* 开始，以 meta.next_cursor 续页；仍需用户在本地配置命名凭据 openalex_api_key。
- 内附可重复的合成正例（sample/fixture.json、body.txt、expected.json），仅验证内置处理器的离线输出，不证明网络、登录、分页或真实站点可用。

字段 `doi`：上游明确返回 null 时，JSONL 和 SQLite JSON 原样保留 null；上游未提供该字段时不输出该键。此版本需要 OmniCrawler 1.3.2 或以上。
