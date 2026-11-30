# Hacker News 榜单

## 一句话简介
通过 Hacker News 官方 Firebase API 采集榜单条目（标题、分数、作者、时间、评论数）。

## 功能说明
- 采集源：`https://hacker-news.firebaseio.com/v0/{topstories|newstories|beststories}.json`
  返回 id 数组，再逐条取 `item/<id>.json`
- 抽取字段：id、title、by、score、time、descendants、url、type
- 排序：由 API 给定，不自行重排
- 匿名可用，无需 key

## 适用场景
- 跟踪技术社区的当日热榜
- 建立条目元数据快照（配合 updates 段做变更检测）
- 按分数/评论数筛出高热度讨论

## 占位符说明
| 占位符 | 必填 | 说明 |
|---|---|---|
| story_type | | 榜单类型：`topstories` / `newstories` / `beststories`，默认 topstories |

## 兼容性
- `min_core_version: >=0.15.0`
- `license: OmniCrawler-MIT`；API 行为依据 HackerNews/API 官方文档；内容版权归各自作者

## 限制
只取榜单 id 列表对应的条目元数据，**不递归取评论正文**（那是另一批请求，成本高，
且与「榜单」这个目标无关）。
翻页靠 before/after id，本模板不做无限回溯。

## 使用方式
1. 在 GUI 模板市场安装（信任根验签通过）
2. 新建任务选择本模板，填写（可选）story_type
3. 运行后 JSONL / CSV / XLSX 三种输出格式
