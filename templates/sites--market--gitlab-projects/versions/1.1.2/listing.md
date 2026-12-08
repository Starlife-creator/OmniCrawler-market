# GitLab 公开项目

用 GitLab 官方 REST API（`/api/v4/projects`）采集**公开项目**的目录信息：
名称、命名空间、星标 / Fork 数、可见性、默认分支、仓库地址、创建与最近活动时间。

## 适合谁

- 想按活跃度盘点一批开源项目（默认 `order_by=last_activity_at&sort=desc`）；
- 需要"这个组织下有哪些项目"的清单，而不是逐个网页去点；
- 想验证「响应头分页」这类接口能不能被本工具接住。

## 翻页怎么工作（这是本模板的重点）

GitLab 的分页链接**只在响应头**里：

    Link: <https://gitlab.com/api/v4/projects?...&page=2...>; rel="next",
          <https://gitlab.com/api/v4/projects?...&page=1...>; rel="first"

所以模板声明的是：

    source:
      pagination:
        type: link-header

宿主每抓一页就读一次 `Link` 头里 `rel="next"` 的地址继续翻；
没有 `rel="next"` 就是到底了。**不猜页码上限**，因此不会出现
「页数填少了少抓、填多了打空页」。

## 参数

| 占位符 | 默认 | 说明 |
|---|---|---|
| `visibility` | `public` | 匿名请求只能看公开项目 |
| `order_by` | `last_activity_at` | 也可用 `created_at` / `star_count` |
| `max_pages` | `10` | 总页数硬上限（防止一次跑太久）|

每页固定取 100 条（GitLab 上限）。

## 已知限制

- **匿名只能看公开项目**；私有项目需要另行配置凭据（本模板不内置任何凭据）；
- 只取项目元数据，**不递归取 issue / merge request / 文件树**；
- GitLab 会在响应里回显大量 `with_*` 参数，属正常现象。

## 验证方式

```powershell
omnicrawler validate --config gitlab_projects.yaml
omnicrawler run --config gitlab_projects.yaml --max-pages 2
```

跑完看 `work/gitlab_projects/state.sqlite3` 的 `pagination_diagnostic`：
`pagination_kind` 应为 `link-header`，`stop_reason` 到底时是 `no_matching_rel`。

## 许可

GitLab API 受其服务条款约束；项目内容保留各自的开源许可。

## 使用范围与离线验收

- 页数预算包含首页；在协议终止或达到预算时停止。达到预算不表示已经取完整个结果集。
- 内附可重复的合成正例（sample/fixture.json、body.txt、expected.json），仅验证内置处理器的离线输出，不证明网络、登录、分页或真实站点可用。

字段 `description`：上游明确返回 null 时，JSONL 和 SQLite JSON 原样保留 null；上游未提供该字段时不输出该键。此版本需要 OmniCrawler 1.3.2 或以上。
