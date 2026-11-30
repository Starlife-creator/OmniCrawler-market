# Hacker News 榜单

通过 Hacker News 官方 Firebase API 采集榜单条目。

## 数据源

`https://hacker-news.firebaseio.com/v0/{topstories|newstories|beststories}.json`
返回一个 id 数组，再逐条取 `item/<id>.json`。

## 判据

- **只读官方公开 API**，匿名可用、无需 key；
- 不抓评论树（那是另一批请求，成本高，且与「榜单」这个目标无关）；
- 排序由 API 给定，不自行重排。

## 限制

只取榜单 id 列表对应的条目元数据，**不递归取评论正文**。
翻页靠 before/after id，本模板不做无限回溯。
