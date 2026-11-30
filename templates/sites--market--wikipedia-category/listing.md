# Wikipedia 分类成员

## 一句话简介
使用 MediaWiki 官方 Action API 采集 Wikipedia 分类下的条目（pageid、命名空间、标题），按 `cmcontinue` 续页。

## 功能说明
- 采集源：`https://<lang>.wikipedia.org/w/api.php?action=query&list=categorymembers`
- 抽取字段：pageid、ns、title
- 分页：`cmcontinue` 令牌；`cmlimit=max` 取每批最大值
- 支持任意语言子域（zh / en / ja / de …）

## 适用场景
- 清点某分类下的全部条目
- 为后续抓取生成种子清单
- 跟踪分类成员增减

## 占位符说明
| 占位符 | 必填 | 说明 |
|---|---|---|
| language | | 语言子域，默认 `zh` |
| category_name | ✓ | 分类名（**不带** `Category:` 前缀） |

## 兼容性
- `min_core_version: >=0.11.1`
- license：模板 MIT；内容遵循 CC BY-SA，API 行为依据 MediaWiki 官方文档

## 限制
只读公开 API，需遵守 Wikimedia 的 User-Agent 与速率要求。
只返回分类的**直接成员**，不递归子分类（需要递归请分多轮跑）。

## 使用方式
1. 在 GUI 模板市场安装
2. 填写 category_name（可选 language）
3. 运行后输出 JSONL / CSV / XLSX
