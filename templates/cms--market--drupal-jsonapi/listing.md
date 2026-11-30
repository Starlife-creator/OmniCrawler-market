# Drupal JSON:API 内容

## 一句话简介
使用 Drupal 核心自带的 JSON:API 采集节点内容，按 `links.next` 自动翻页。

## 功能说明
- 采集源：`/jsonapi/node/<bundle>`（Drupal 8+ 核心模块，无需额外插件）
- 抽取字段：节点 uuid、标题、正文、创建/修改时间、作者
- 分页：标准 JSON:API `page[offset] / page[limit]`，本模板跟随 `links.next`
- 支持 `filter` / `sort` / `include` 查询参数（按站点权限）

## 适用场景
- 采集 Drupal 站点（政府、高校、企业官网常见）的文章与公告
- 建立结构化内容库并跟踪修改

## 占位符说明
| 占位符 | 必填 | 说明 |
|---|---|---|
| site_url | ✓ | Drupal 站点根地址 |
| bundle | ✓ | 内容类型机器名，如 `article` / `page` |

## 兼容性
- `min_core_version: >=0.11.1`
- license：模板 MIT；内容版权归站点

## 限制
只在站点**启用了 core JSON:API 模块**时可用（Drupal 8.7+ 默认开启）。
未发布/受权限保护的内容不会出现在接口里 —— 本模板不尝试绕过。

## 使用方式
1. 在 GUI 模板市场安装
2. 填写 site_url 与 bundle
3. 运行后输出 JSONL / CSV / XLSX
