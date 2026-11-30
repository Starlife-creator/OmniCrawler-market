# SEC EDGAR 公司披露

## 一句话简介
使用 SEC EDGAR 公开 submissions 接口，按 CIK 取公司申报文件清单（10-K/10-Q/8-K 等）。

## 功能说明
- 采集源：`https://data.sec.gov/submissions/CIK{cik}.json`（免 key）
- 抽取字段：form（申报类型）、accessionNumber、filingDate、reportDate、primaryDocument
- 返回结构里 `filings.recent` 是**列式数组**（5 个平行数组），不是对象数组

## 适用场景
- 跟踪某公司的定期报告与临时公告
- 建立财报发布时间线
- 与财务数据源做时间对齐

## 占位符说明
| 占位符 | 必填 | 说明 |
|---|---|---|
| cik | ✓ | 公司 CIK，**必须 10 位**（不足补前导零） |

## 兼容性
- `min_core_version: >=0.15.0`
- `license: OmniCrawler-MIT`；数据属公有领域（美国政府作品），接口依据 SEC 文档

## 限制
只取**申报清单**，不解析申报正文（正文是 HTML/XBRL，需要另一套提取）。
**SEC 要求 User-Agent 带真实联系方式**，缺了会被 403 —— 请把 header 里的邮箱改成自己的。
`filings.recent` 只含最近 1000 份；更早的在 `filings.files` 里的分片文件中，本模板不追。

## 使用方式
1. 在 GUI 模板市场安装（信任根验签通过）
2. 新建任务填写 cik
3. 运行后 JSONL / CSV / XLSX 三种输出
