## 0.4.3

更新市场说明；处理策略、兼容下限与权限不变。

## 0.4.2

宿主 ≥1.3.1：只订阅启停及抓取前后四类事件。遇到 304 且没有本插件可验证的历史指纹时标记 unassessed，不把未知基线报成未变化；已知指纹仍按 unchanged 处理。

# 变更记录

## 0.4.1 — 2026-11-02

修复宿主持久状态为合法空值时被当成旧指纹读取的问题；语义状态仅在值为对象时采用。`state.set` 现在必须返回 `saved: true` 才报告持久范围，保存失败降级为 current_run_only，raw hook 输出 persisted/redirect_persisted 以便诊断。

## 0.4.0 — 2026-10-04

钩子的原始哈希与处理器语义哈希分开。处理器按策略摘要保存独立持久基线；文本空白规范化在两种启用路径中保持一致。JSON 支持显式字段忽略与数组排序；JSON 字符串内部空白保持语义。

normalize_text: true；json_ignore_fields: ['/time']；json_sort_arrays: ['/tags']。字段使用 JSON Pointer，最多 50 项，每项最多 500 字符与 32 层；启用 JSON 规范化时正文上限 8 MiB。策略变化建立新基线；旧 raw 基线继续用于 HTTP 重验证。

保留 state schema 1，新增 semantic.v2 命名空间避免误读旧 raw 基线。只使用 hook 时是 raw_bytes 判定；processor 是 semantic 判定。304 不覆盖正文基线。正文区域 CSS 比较和跨插件正文复用需要另行设计，未纳入此版本。
