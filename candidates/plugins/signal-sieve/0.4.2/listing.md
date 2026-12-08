# Signal Sieve 0.4.2（待签候选，非已发布包）

正文提取不需联网、模型、额外依赖或新增权限。导航栏、侧栏仍过滤；页面级菜单状态类名、普通词里的 nav 不再令整篇正文变空。
在任务的 `extract.extractor` 选择 `signal-sieve`；`extract.extractor_options.mode` 可选 balanced、precision、recall。

- 默认把未匹配记入支持结构化回执的宿主的运行摘要 `extraction_no_match` 和提取步骤，不把 `extraction_diagnostic` 伪造成业务记录。旧选项 `emit_diagnostics` 不再产生业务行。没有正文不等于记录已删除。
- 如果每一页都应是正文，设置 `extract.extractor_options.require_article: true`，未匹配时报告提取错误。没有回执协议的旧宿主也会显式报错，绝不静默交付零条。不要将其作为旧宿主的无差别兼容更新。
- 输入正文缺失、非合法 base64 或字节数不符属于协议错误；空响应、没有候选块、候选均属噪声、未达门槛分别记账。回执不含页面内容、URL 或候选文本。
- 发布前用带此宿主修复的正式版本确认最低版本、补维护者签发及市场校验；本候选不修改正式签名目录。
