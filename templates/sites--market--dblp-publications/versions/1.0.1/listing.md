# DBLP 论文检索

## 一句话简介
使用 DBLP 公开检索 API 按关键词采集计算机领域论文（标题、作者、会议、年份、DOI）。

## 功能说明
- 采集源：`https://dblp.org/search/publ/api?q=<query>&format=json&h=N`
- 抽取字段：title、authors、venue、year、doi、ee、type
- 分页：`h` 控制每批条数；`f` / `first` 控制偏移
- 匿名可用，无需 key

## 适用场景
- 计算机领域论文检索与归档
- 会议/期刊产出统计
- 作者成果追踪

## 占位符说明
| 占位符 | 必填 | 说明 |
|---|---|---|
| query | ✓ | 检索关键词 |
| hits | | 每批条数，默认 100 |

## 兼容性
- `min_core_version: >=0.15.0`
- `license: OmniCrawler-MIT`；API 行为依据 DBLP 文档；书目数据以 CC0 为主

## 限制
只覆盖计算机领域（DBLP 的收录范围就是 CS）。
DBLP 是**书目**库，不提供全文下载 —— 本模板也不尝试抓 PDF。
作者字段在 JSON 里可能是对象或数组，交由通用 JSON 抽取处理。
不补全缺失 DOI（宁可留空，也不猜）。

## 使用方式
1. 在 GUI 模板市场安装（信任根验签通过）
2. 新建任务填写 query（可选 hits）
3. 运行后 JSONL / CSV / XLSX 三种输出格式

## 离线样例

从每个 hit 的 info 交付字段。authors 保留 API 的作者对象或数组，DOI 可为空。

样例使用合成数据，可安装后离线试跑。
