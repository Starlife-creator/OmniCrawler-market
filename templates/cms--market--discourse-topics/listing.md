# Discourse 论坛主题列表

## 一句话简介
调用 Discourse 实例的公开 JSON 接口，按分类拉取主题列表（标题、作者、回复数、浏览量、最后活动时间）。

## 功能说明
- 采集源：`<站点>/latest.json` 或 `<站点>/c/<分类>.json`（Discourse 内建的公开只读接口）
- 抽取字段：主题 id、标题、slug、发帖人、回复数、浏览量、创建/最后活动时间
- 分页：`page` 参数递增；站点开启 `?print=true` 时可加长列表
- 不做登录：只读公开板块

## 适用场景
- 跟踪某个技术社区的新帖
- 汇总分类下的热门主题（按 `views` / `posts_count` 排序）
- 建立帖子变更监控（配合 updates 段）

## 占位符说明
| 占位符 | 必填 | 说明 |
|---|---|---|
| site_url | ✓ | 论坛根地址，如 `https://meta.discourse.org` |
| category_slug | | 分类 slug；留空则取全站最新 |

## 兼容性
- `min_core_version: >=0.11.1`
- license：模板 MIT；帖子内容版权归原作者与站点

## 限制
需要登录才能看的板块不支持（本模板不带凭据）。
站点若关闭了匿名 JSON 接口（返回 403/HTML），会如实失败而不是静默返回空。

## 使用方式
1. 在 GUI 模板市场安装（信任根验签通过）
2. 新建任务选择本模板，填写 site_url 与（可选）category_slug
3. 运行后输出 JSONL / CSV / XLSX
