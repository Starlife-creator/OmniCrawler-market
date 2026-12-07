# WordPress REST API 文章

## 一句话简介
用 WordPress 核心 REST API 分页采集文章（标题、正文、作者、分类、发布时间），默认每页 100 条。

## 功能说明
- 采集源：`/wp-json/wp/v2/posts`（WP 4.7+ 核心自带，无需插件）
- 抽取字段：id、date、slug、title、excerpt、content、author、categories、tags、link
- 分页：`page` + `per_page`（上限 100）
- 支持 `after` / `before` / `categories` / `search` 过滤

## 适用场景
- 采集 WordPress 站点（占全球 CMS 很大比例）的文章
- 建立内容归档与更新监控

## 占位符说明
| 占位符 | 必填 | 说明 |
|---|---|---|
| site_url | ✓ | WordPress 站点根地址 |

## 兼容性
- `min_core_version: >=0.11.1`
- license：模板 MIT；文章版权归站点与作者

## 限制
只在站点**未禁用** REST API 时可用（部分安全插件会关掉，返回 401/404）。
草稿与私密文章不会出现在公开接口里 —— 不尝试绕过。
`/wp-json/wp/v2/posts` 只返回 `post` 类型；自定义文章类型需把路径改成 `/wp/v2/<type>`。

## 使用方式
1. 在 GUI 模板市场安装
2. 填写 site_url
3. 运行后输出 JSONL / CSV / XLSX
