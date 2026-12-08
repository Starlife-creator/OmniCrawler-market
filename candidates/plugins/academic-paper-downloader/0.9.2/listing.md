## 0.9.2 候选：新版宿主、运行报告与书目种子

**上架前置条件：** 公开标签 v1.3.1 的子进程源适配器缺少种子源的空 discover 方法，会在已生成记录后仍把正常页面标成失败。本候选的完整 source 管线依赖带该宿主修复的源码，不是原版 v1.3.1 的端到端验收。首次正式发布该修复时，将兼容下限改为实际首个包含修复的版本并重签；此之前不要上架本候选。

适用宿主 ≥1.3.1，使用插件解释器中的 pypdf 6.18.x（已验 6.18.0）；不要把旧宿主/组件的配方收据当作 Python 依赖。结构损坏、加密（含空用户密码）及同页 DOI 明确不符的 PDF 不交付。

托管模式仅订阅 before_run、after_run。若本次运行未使用此插件的源或处理器，不访问期刊网站、不生成空报告。实际参与时，托管报告只纳入本次运行经宿主交付视图选定的论文记录；已下载但未核对 DOI 的记录不计成功，处理器错误单列统计。旧项目跨次积累的 DOI 状态不会混入。CSV、HTML 和一个 JSON 回执均通过已有的宿主工件权限生成；回执分别记录文件名、字节数、SHA-256，并区分 delivered / partial / failed。请查看任务工件中的 apd-report-*，不要仅以主任务成功断定报告也齐全；宿主 1.3.1 不自动展示全部 hook 回执。

选择本插件为 source 时，旧脚本的 academic:// 虚拟种子并不受宿主 HTTP 管线支持。对在 Crossref 登记的书目，只有主动设置 `source.seed_provider: crossref` 才将选定 DOI 用于 `https://api.crossref.org/works/<编码 DOI>` 的元数据请求；书目标题和附件原件不作为这个请求的参数。该选择**不是**向任何 DOI 注册机构都保证成功，也不会绕过域、凭据、机器人或其他访问规则。未选择不会隐式对外查种子；`source.dry_run: true` 仅做本地计划。配置 `extract.mode: academic-paper-downloader` 让正常处理环节消费书目请求。不使用真实站点的验证不等于出版平台联网验收。

# Academic Paper Downloader（academic-paper-downloader）

版本：0.9.2（未签名候选），发布时须重新签名。

## 功能

批量从 Web of Science 导出文件解析 DOI，经 OA 直连与学术 API（Crossref / Unpaywall / OpenAlex）探测获取 PDF，校验后交付。0.9.0 起网络请求与产物交付全部经宿主：HTTP 走宿主 `network.fetch`（遵守宿主 ScopePolicy / robots / 配额），PDF 经宿主 `artifact.stream` 分块写入并提交，本地 workspace 不再保存 PDF 文件，记录以 `artifact_id` 引用宿主工件。

DOI 交叉核对为强校验：请求了 DOI 但 PDF 中提不到 DOI ⇒ 标记未核验（反爬挑战页 / 登录页都提不到 DOI）；提取到但与请求不一致 ⇒ 拒绝并清理。证据字段记录渠道、去凭证来源、大小、校验等级、DOI 核验状态与耗时；URL 去除用户信息、查询与片段。

## 配置与状态

本版本要求已声明的 pypdf 完成结构检查，不再以文件头证明 PDF 有效。解析器缺失不属于支持配置。重试与取消沿用原有策略。PDF 原文仍可能包含用户采集的敏感内容；不声称自动脱敏。XML 下载不属于此版本。

机构代理配置在面板保留为只读展示：宿主 `network.fetch` 不应用代理，下载一律经宿主 EgressBroker，插件不做代理健康探测或代理级重试路由。

## 降级能力（0.9.0 明确不支持）

宿主 SDK 不提供对应能力时，插件拒绝执行并记录事件，不回退到直连或自建浏览器：机构登录（宿主无交互浏览器 / 登录会话能力，Cookie 不存储、不落盘）、代理探测（宿主不暴露代理参数）、无头浏览器通道（宿主无浏览器执行能力）。缺宿主 SDK 时对应步骤抛错由调用方分类，绝不静默成功。

## 权限与数据去向

声明权限：network:scoped, records:read, state:read, state:write, secrets:read, files:read, artifacts:write, temp:write。网络目标限于声明的出版商与学术 API 域名；产物由宿主管控（大小上限、命名、审计）。Cookie 属会话凭证，插件不写入任何文件。

## 兼容与许可

最低核心版本：1.3.1；执行模式：subprocess；许可：MIT。

默认处理器从 result.request.meta.paper 接收上游 DOI、从 options 接收处理设置；缺 DOI 明确失败，不从远端响应或页面读取执行配置。旧版直接调用的 paper/config 形式继续兼容。


宿主严格运行时，输入由已授权的 `files.read` 读取，PDF 临时校验和本次会话锁仅写入宿主分配的私有临时目录；不会写入已签名的安装目录。新签名版本需要单独确认 `temp:write`。不同隔离会话之间不承诺同一个文件锁；以宿主工件和任务运行状态为准。读取权限、传输上限或临时目录条件不满足时明确失败，不会退回访问任意目录。
