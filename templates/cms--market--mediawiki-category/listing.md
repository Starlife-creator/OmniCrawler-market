# MediaWiki 分类成员（通用）

## 一句话简介
用 MediaWiki 官方 Action API 采集**任意** MediaWiki 站点（不只是 Wikipedia）的分类成员，支持 continuation 续页。

## 功能说明
- 采集源：`/api.php?action=query&list=categorymembers`
- 抽取字段：pageid、ns（命名空间）、title
- 分页：`cmcontinue` 令牌续页（这是 MediaWiki 的官方机制，不是页码）
- 可按命名空间过滤（`cmnamespace`）

## 适用场景
- 企业内部 Wiki、维基农场的分类清点
- 与 `sites/market/wikipedia-category` 的区别：那个针对 Wikipedia，这个面向任意 MediaWiki 站点

## 占位符说明
| 占位符 | 必填 | 说明 |
|---|---|---|
| site_url | ✓ | MediaWiki 根地址，如 `https://wiki.example.org` |
| category_name | ✓ | 分类名（**不带** `Category:` 前缀） |

## 兼容性
- `min_core_version: >=0.11.1`
- license：模板 MIT；内容遵循各站点许可（常见 CC BY-SA）

## 限制
只读公开 API；被 `$wgGroupPermissions` 保护的分类读不到。
私有 Wiki 需自行加鉴权，本模板不带凭据。

## 使用方式
1. 在 GUI 模板市场安装
2. 填写 site_url 与 category_name
3. 运行后输出 JSONL / CSV / XLSX
