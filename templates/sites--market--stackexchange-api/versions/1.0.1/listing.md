# Stack Exchange 问答

使用 Stack Exchange API 按标签采集问题标题、分数、回答数及 API 标注的回答状态。

## 参数

- `tagged`：标签（分号分隔多标签）
- `pagesize`：本次返回条数（最多 100）

本模板取一次 questions 响应。is_answered 是 API 的回答状态；采纳回答编号用 accepted_answer_id 表示，源响应未提供时留空。注意 API 配额与退避要求。

## 离线样例

交付字段 answers 对应 answer_count。采纳回答编号 accepted_answer_id 可缺失。

样例使用合成数据，可安装后离线试跑。
