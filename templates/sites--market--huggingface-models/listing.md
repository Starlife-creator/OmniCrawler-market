# Hugging Face 模型

## 一句话简介
使用 Hugging Face 公开 API 按检索词采集模型元数据。

## 功能说明
- 采集源：`huggingface.co/api/models`
- 字段：modelId、downloads、likes、pipeline_tag（任务类型）
- `full=true` 会带完整文件清单

## 适用场景
- 按任务类型调研可用模型
- 跟踪模型热度变化
- 建立模型许可清单

## 占位符说明
| 占位符 | 必填 | 说明 |
|---|---|---|
| search | ✓ | 检索词 |
| limit | | 每页条数，默认 50 |

## 兼容性
- `min_core_version: >=0.15.0`
- `license: OmniCrawler-MIT`；各模型许可不同，见 `cardData.license`

## 限制
**只取元数据，不下载权重**（动辄几十 GB）。
`downloads` 是**近 30 天**下载量，**不是累计总量** —— 当累计用会得出完全错误的结论。
`full=true` 会让响应显著变大；只要基本信息时去掉它。
本模板**不解析模型卡内容**（那是 Markdown 正文，需另一套处理）。

## 使用方式
1. 在 GUI 模板市场安装
2. 填写 search
3. 运行后 JSONL / CSV / XLSX 输出
