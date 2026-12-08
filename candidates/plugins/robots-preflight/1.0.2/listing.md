# robots 预检

在批量抓取**之前**回答：这批 URL 里有多少条会被 robots.txt 拦住、依据是哪一条规则。

## 解决什么

宿主的 EgressBroker 会拒绝违反 robots 的请求，但那是**逐请求**发生的：
一批 500 条 URL 跑到第 300 条才被拒，前面的请求已经发出去了。
准备阶段先做一次批量核对，用户**在抓之前**就知道结果。

## 判据（RFC 9309 要点）

1. **最长匹配优先**：`/a/b` 比 `/a` 更具体，命中更长的；
2. **Allow 与 Disallow 同长时 Allow 优先**；
3. **`*` 与 `$` 通配**；
4. **User-agent 分组**：先精确匹配，再 `*`；都不匹配则该 URL 允许；
5. **不猜「拉不到 robots 时算什么」**：没有 robots 文本就返回 `status: unknown`，
   由宿主按它自己的 fail-closed 策略决定。

## 操作

- `check`：传入 `urls` 与 `robots_text`，返回逐条结论 + `crawl_delay`。

## 限制

**无网络能力**：robots.txt 由调用方取好后传进来（保证可复现、可审计）。
不实现 sitemap 声明解析，也不判断「这条 URL 是否有意义」——只回答 robots 问题。

## 宿主契约 2

使用 processor 读取已经由宿主抓取的 robots.txt。options.urls 提供同站点的绝对 URL，options.user_agent 可选。响应失败或 URL 属于其他站点时返回未知，宿主仍负责执行采集策略。

只做离线预检，不执行抓取或更改宿主 robots 规则。User-agent 不区分大小写，路径匹配区分大小写；无法取得同源 robots 文本时状态仍为未知。
