# Remotive 远程职位

## 一句话简介
使用 Remotive 公开 API 按分类采集远程职位。

## 功能说明
- 采集源：`remotive.com/api/remote-jobs`
- 字段：title、company_name、candidate_required_location、salary、publication_date
- 免 key

## 适用场景
- 按职能跟踪远程岗位
- 建立岗位地域限制分布
- 观察薪资区间写法

## 占位符说明
| 占位符 | 必填 | 说明 |
|---|---|---|
| category | | 分类（`software-dev` / `design` / `marketing` 等），默认 software-dev |
| limit | | 返回条数，默认 50 |

## 兼容性
- `min_core_version: >=0.15.0`
- `license: OmniCrawler-MIT`；职位数据归 Remotive 与各招聘方

## 限制
Remotive 的 API 条款要求**保留来源标注并链接回原站** —— 展示时请遵守。
`salary` 是**自由文本**（"$120k-$160k"、"Competitive"），本模板**不做解析** ——
格式太杂，解析必然出错。要结构化薪资需另行清洗。
`candidate_required_location` 是文本（"Worldwide" / "USA Only"），不是结构化字段。

## 使用方式
1. 在 GUI 模板市场安装
2. 填写（可选）category
3. 运行后 JSONL / CSV / XLSX 输出

## 离线样例

每个职位保留 job_id 和原始职位链接 url。对外展示职位时请保留来源归属与回链。

样例使用合成数据，可安装后离线试跑。
