# Catalog Schema（`catalog.json`）

`catalog.json` 是插件市场的**索引文件（派生物）**。应用端的「市场面板」读取它，向用户展示
可安装的插件、模板与组件，并据此获取和核验对应内容。

> ⚠️ **不要手改 `catalog.json`**。它是 `tools/generate_catalog.py` 从
> 现代 overlay `plugins/<id>/market.yaml`（每个插件一个，正式条目元数据源）与
> 模板的 `template.yaml` / `market.yaml` 以及组件的 `recipe.json` / `listing.md` 等来源聚合生成的。旧版单文件轨遗留的
> `plugin.yaml` 仅作历史兼容，不再是现代条目数据源。修改元数据
> 请按条目类型修改对应来源，再运行 `python tools/generate_catalog.py`。
> CI（`.github/workflows/validate.yml`）会用 `--check` 校验生成物一致性。

## 顶层字段

| 字段 | 类型 | 说明 |
|------|------|------|
| `schema_version` | int | catalog 格式版本，当前 `1` |
| `generated_at` | string (ISO8601) | 生成时间，便于缓存失效（一致性校验时忽略） |
| `publisher` | string | 目录发布者（默认取首个插件的发布者，可用 `--publisher` 覆盖） |
| `trust_model` | string | 信任模型，当前为 `dual-rail-ed25519`：创作者和维护者分别签署同一份整包 manifest |
| `trust_public_key_ref` | string | 验签公钥引用（相对 registry 基址的路径，本目录 `keys/plugin_trust.pub.pem`；与应用 `plugins.trust_public_key` 是同一把公钥） |
| `plugins` | array | 已审核插件条目数组 |
| `templates` | array | 已审核模板条目数组（可为空） |
| `components` | array | 组件配方条目数组（字段见下文） |
| `sequence` | int | 单调递增目录版本号（每次生成更新）。客户端防重放：拒绝接受 sequence 回退的 catalog |
| `tombstones` | array | **可选**（仓库根存在 `tombstones.json` 时输出）。已下架条目 `[{id, removed_at, reason}]`；与现存插件/模板目录冲突会被生成器拒绝（下架条目不得在线）。应用端据此给出"已下架"提示而非静默缺失 |
| `official_publishers` | array | **必填**（生成器写死来源 `catalog_lib/common.py::OFFICIAL_PUBLISHERS`）。官方认证作者名单 `["starlife", ...]`（维护者 2026-09-22 拍板，首位即维护者本人；新增官方作者在该常量追加）。应用端将条目的 `publisher` 与名单比对：命中即「官方」徽章。★ 名单随 catalog 签名发布、不可篡改；与「已审核」（流程状态，`maintainer_package_signature_file`）是两个独立维度（M5），**非互斥** |
| `benchmark_trusted_keys` | object | | **可选**（随已签名目录发布）。成绩签发可信公钥映射 `{key_id: Ed25519 public PEM}`；无此映射、未知 issuer 或验签失败一律不显示实测徽标。与插件包签名信任根分开用途，不能仅凭包签名替代成绩签名 |

## 插件条目字段（`plugins[]`）

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `id` | string | ✓ | 插件唯一 ID，正则 `^[a-z][a-z0-9_-]{1,63}$` |
| `name` | string | ✓ | 展示名 |
| `version` | string (semver) | ✓ | 插件版本 |
| `publisher` | string | ✓ | 发布者 |
| `category` | string | ✓ | 市场业务分类，仅用于展示与检索，可以由开发者命名。它不决定运行路由 |
| `plugin_types` | array[string] | 新条目必填 | 宿主控制的运行扩展点。支持 `source/fetcher/processor/exporter/auth_provider/parser/extractor/transformer/hook/resource_provider/view`；`view` 是宿主固定组件的隔离声明式界面，原生 `ui` 仅限受信任本地契约 1 插件，不进入市场。旧条目缺失时客户端可从 category/tags 保守推断 |
| `summary` | string | ✓ | 一句话功能摘要 |
| `description_file` | string | ✓ | **功能说明**文件相对路径（即 `listing.md`） |
| `plugin_file` | string | ✓ | 插件代码相对路径 |
| `signature_file` | string | ✓ | detached 签名相对路径（与 `plugin_file` 同名 + `.sig`） |
| `signature_algorithm` | string | ✓ | 当前固定 `ed25519` |
| `permissions` | array[string] | ✓ | 插件声明的权限列表（空数组表示无） |
| `compatible_core` | string | ✓ | 兼容的核心版本约束，如 `>=2.7.0` |
| `license` | string | ✓ | 无隐式默认。插件须为 SPDX 白名单内标识：`Apache-2.0`、`BSD-2-Clause/3-Clause`、`0BSD`、`CC0-1.0`、`ISC`、`MIT`、`MPL-2.0`、`Unlicense`（★ 2026-09-22 起**不含** AGPL/GPL 系，与主仓 `plugin_audit.LICENSE_ALLOWLIST` **同集合**，由主仓双向断言锁死）；白名单外（如 `AGPL-3.0-*`、`GPL-2.0-*`、`GPL-3.0-*`、`CC-BY-NC-*`、`LicenseRef-*`）拒绝。模板的 license 为数据与服务条款说明，使用自由文本但仍必填 |
| `execution_mode` | string | | `in_process` \| `subprocess`；缺省为 `subprocess`，非法枚举拒绝。`in_process` 需要显式高风险审批 |
| `domains` | array[string] | | network 权限的域名白名单（随 domains 同机制受门 1 校验） |
| `input_files` | array[string] | | `files:read` 权限的路径白名单；不得使用旧字段名 `files` |
| `required_capabilities` | object | | **宿主协议**最低版本，例如 `{"records.page": ">=1"}`；不满足时客户端在执行插件代码前拒载。★ 键必须先过 `CAPABILITY_VERSIONS`，写 `ocr.*` 会被当场拒绝 |
| `requires_components` | array[string] | | **组件能力**需求，例如 `["ocr.paddle"]`；由 `component_capability.check_market()` 判断是否有组件覆盖，未覆盖即拒绝发布。与上一行是两件事：一行是「宿主协议版本」，一行是「要装哪个组件」 |
| `state_schema_version` | integer | | 插件私有状态 schema，正整数；升级时必须显式迁移，插件版本升级本身不切断状态 |
| `dependencies` | array[object] | | `[{name, version, license}]`；空数组合法。门 3 校验声明↔实测导入图双向一致 + 许可白名单 |
| `creator_signature_file` / `creator_identity_file` | string | | 旧版单文件创作者签名与公钥身份字段；现代包使用下方整包签名字段 |
| `creator_fingerprint` | string (hex32) | | **创作者公钥指纹**（由清单的 `author_fingerprint` 生成）。多源聚合的**去重键**是 `(id, creator_fingerprint)`：同一 `id` 从不同指纹出现 ⇒ 双方标冲突交用户判断；缺该字段会退化为 `(id, "")`，把不同创作者的同名插件静默并成一条 |
| `package_manifest_file` | string | 现代包必填 | 创作者签名的规范整包 manifest 路径 |
| `creator_package_signature_file` | string | 现代包必填 | 创作者对整包 manifest 的签名 |
| `maintainer_package_signature_file` | string | 发布态必填 | 维护者对同一 manifest 字节的复签 |
| `package_manifest_sha256` | string | 现代包必填 | `package_manifest_file` 所指文件原始字节的 SHA-256，64 个小写十六进制字符，无前缀。该 manifest 的类型、ID 和版本也须与当前条目一致 |
| `benchmark_receipt` | object | | **可选** 签名实测成绩回执。静态页与桌面端均需验签并核对包摘要、平台、提供者、样本摘要、分母、请求预算、有效期、无失败尝试和实际执行后才显示；任何一项缺失/不符/过期/篡改即不显示徽标，见 `tools/discovery/_benchmark_badges.py` 与主仓 `services/benchmark_admission.py` |
| `tags` | array[string] | | 标签，便于检索 |
| `updated_at` | string (date) | | 最近更新日期 |
| `homepage` | string (URL) | | 插件主页（可选） |

使用统一交付脱敏的插件可声明 `privacy.redact: ">=1"`。宿主按用户策略处理插件提交的数据与证据；记录读取沿用已批准的 `records:read` 能力。

声明式资源与界面权限中，`resources:read` 只访问用户明确授予的不透明目录句柄；
`surfaces:background` 只控制宿主拥有的背景表面；`render:local` 允许断网本地 HTML 快照；
`render:scripted` 额外允许在隔离 Chromium 中执行本地脚本或最高 5 FPS 的受限帧流，属于高风险
独立授权。市场仍不接受
第三方 QWidget、QSS、绘制回调或任意网页嵌入。

## 模板条目字段（`templates[]`）

模板与插件共享整包双签、作者归属和 catalog 验证机制。条目由生成器从
`templates/<id>/template.yaml` 的 `template:` 块提取：

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | string | 模板 ID，允许层级命名（`generic/single-page`） |
| `name` / `version` / `category` | | 取自 `template:` 块 |
| `publisher` / `author_fingerprint` | | 市场字段（`template:` 块必填，须与 `authors/` 一致） |
| `summary` | string | 取自 `template:` 块的 `description` |
| `template_file` | string | 模板文件相对路径（`templates/<id>/template.yaml`） |
| `signature_file` | string | 签名相对路径（`templates/<id>/template.yaml.sig`） |
| `description_file` | string | 功能说明相对路径（存在 `listing.md` 时生成） |
| `compatible_core` | string | `>=` + `template:` 块的 `min_core_version` |
| `license` / `tags` / `updated_at` | | 取自 `template:` 块（`updated_at` ← `verified_at`） |
| `package_manifest_file` / `creator_package_signature_file` / `maintainer_package_signature_file` / `package_manifest_sha256` | string | 与插件相同的现代整包双签字段；模板不再使用较弱的旁路信任模型 |
| `creator_fingerprint` | string (hex32) | 与插件条目**同一语义、同一取值来源**（`author_fingerprint`）；客户端对 `templates` 用同一套 `(id, creator_fingerprint)` 去重键 |

## 组件条目字段（`components[]`）

组件条目索引的是**配方和上游构件**，不是市场托管的组件包。`recipe_digest`
用于核对配方；每个构件另有自己的 SHA-256，不能用配方摘要代替。

以下是生成器的契约，不是某次发布的库存统计。要回答“有哪些版本”或“多少条带某字段”，
以目标版本的 `catalog.json` → `components[]` 为准；同一目录中的各组件可独立升级。

### 每条都输出的字段

| 字段 | 类型 | 来源 | 说明 |
|------|------|------|------|
| `id` | string | `recipe.json` 所在目录名 | 组件唯一 ID；重复 ID 被拒绝。条目按 ID 升序列出 |
| `name` | string | `recipe.description`，为空时回落到 `id` | 展示名，不要求与 ID 不同 |
| `version` | string | `recipe.version` | 该组件自己的配方版本；不设全目录统一版本 |
| `publisher` | string | `creator.identity` 中的 `username` 或 `name` | 不能取到有效名称时为 `unknown` |
| `kind` | string | `recipe.kind`，缺省 `wheel-pack` | 如 `wheel-pack`、`data` 或 `native`；不要从入口猜测 |
| `recipe_file` | string | 配方相对 registry 根的路径 | 使用 POSIX 分隔符；分类布局为 `components/<分类>/<id>/recipe.json` |
| `recipe_digest` | string (hex64) | 规范化配方的 SHA-256 | 对 `json.dumps(recipe, sort_keys=True, ensure_ascii=False, separators=(",", ":"))` 的 UTF-8 字节取摘要。仅改 JSON 缩进或对象键顺序不会改变摘要 |
| `platforms` | array[string] | `recipe.platforms` | 支持平台 |
| `architectures` | array[string] | `recipe.architectures` | 全局支持的架构 |
| `python_abi` | array[string] | `recipe.python_abi`，缺省 `[]` | Python ABI 声明，用于下载前的兼容性判断 |
| `provides` | array[string] | `recipe.provides`，缺省 `[]` | 组件提供的能力，如 `ocr.paddle`；与插件的需求字段 `requires_components` 配对 |
| `creator_fingerprint` | string | 创作者整包签名通过、清单绑定当前配方及 ID / 版本后才给出 | 由实际 Ed25519 公钥推导；旧目录缺失时不能据同名跨源折叠 |
| `artifact_selection_version` | int | 值为 1 时，构件列表完整保留安装器所需的筛选信息 | 可按本机平台、架构和 ABI 计算待下载声明量；不是缓存命中后的流量 |
| `platform_matrix` | object | 仅当配方声明时保留 | 平台、架构、ABI 与构件下标的精确组合 |
| `platform_architectures` | object | `recipe.platform_architectures`，缺省 `{}` | 限定某一平台可用的架构子集 |
| `entry` | object | `recipe.entry` | 按配方声明传递；不要假设纯数据组件也有 `runner` 或 `module` |
| `artifacts` | array[object] | `recipe.artifacts` | 至少一项，每项有 `sha256` 和 `size`。远程构件（默认）用 `url`，内置构件用 `builtin_path` |
| `declared_total_bytes` | int | 各构件 `size` 求和，未声明的大小按 0 计 | 用于展示已声明的下载体积 |
| `description_file` | string | 同目录的 `listing.md` | 功能说明相对路径；缺少文件或其摘要与 manifest 声明不符时拒绝生成 |
| `package_manifest_file` | string | 同目录的 `package.manifest.json` | 记录说明文件摘要的整包 manifest 路径；不能缺失 |

### 展示用派生字段（每条都输出）

| 字段 | 类型 | 来源 | 说明 |
|------|------|------|------|
| `summary` | string | `listing.md` 首个 H1 后的首段正文，连续行按空格合并 | B4-8 派生。没有标题或可用正文时拒绝生成，不以引擎名补位 |
| `category` | string | `recipe_file` 中紧随 `components/` 的分类目录，例如 `components/convert/roman/recipe.json` → `convert` | B4-8 派生。仅用于展示与检索，不是 `entry.engine`；扁平路径缺分类时拒绝生成 |

摘要与分类只依赖内容和路径。生成器不为组件写入 `updated_at`，也不以文件 mtime 或 Git 时间伪造更新时间。

### 条件输出字段

| 字段 | 类型 | 出现条件 | 说明 |
|------|------|------|------|
| `creator_package_signature_file` | string | 存在 `package.manifest.creator.sig` | 创作者对整包 manifest 的签名 |
| `creator_identity_file` | string | 存在 `creator.identity` | 创作者身份文件 |
| `creator_signature_file` | string | 存在 `creator.sig` | 兼容旧版的单文件签名 |
| `deprecated` | string 或 object | 配方声明停更 | 原因及可选替代项；见文末「停更及替代指引」 |

不要从可选文件是否被索引，推断组件具备插件条目的所有签名字段。
例如组件条目不输出 `maintainer_package_signature_file` 或 `package_manifest_sha256`。

### 维护时查哪里

- 聚合和字段来源：`tools/catalog_lib/build.py::_entry_from_component_recipe`；摘要、分类及说明文件摘要校验：`tools/catalog_lib/listing.py`。
- `tools/generate_catalog.py --check` 比对生成目录与已提交目录；`.github/workflows/components-runnable.yml` 检验构件与运行行为。前者不能代替装配，后者不能代替目录比对。
- `tools/check_component_recipes.py` 负责配方自洽性；主仓对应检查在 `OmniCrawler/tools/gates/check_component_recipes.py`。更改仓库根的本文档不需要改动配方、签名或目录。

## 清单源（`plugins/<id>/market.yaml` overlay）

现代正式条目每个插件一个 `market.yaml` overlay，是 `catalog.json` 条目的市场侧数据源；
创作者签名载荷（`package.manifest.json` + `plugin.py` 内 `PLUGIN_METADATA`）保持原字节，
overlay 只承载市场展示与审核状态字段。字段与上表一致，另外两个键**不**进入
`catalog.json` 条目：

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `author_fingerprint` | string | ✓ | 发布者公钥指纹（SHA-256 前 16 字节 hex），必须与 `authors/` 中该发布者的记录一致 |
| `files` | array[string] | | 扫描期允许列表元数据，不进入条目 |

旧版单文件轨遗留的 `plugin.yaml` 仅作历史兼容；生成器会拒绝 overlay 中的未知字段
（防止拼写错误静默丢弃）。

### 作者记录（`authors/<market_handle>.yaml`）

每个发布者一个 YAML 文件（文件名 = `username`）：

| 字段 | 类型 | 说明 |
|------|------|------|
| `market_handle` | string | 市场内唯一且稳定的句柄；文件名必须与它一致 |
| `requested_username` | string | 创作者本地请求名，可以与其他指纹重复 |
| `username` | string | 兼容字段，现代记录等于 `market_handle` |
| `display_name` | string | 展示名；不参与身份验证 |
| `pubkey_ref` | string | 签名公钥 PEM 的相对路径（相对于 `authors/` 目录） |
| `fingerprint` | string | 公钥 SHA-256（ed25519 公钥原始 32 字节）前 16 字节 hex |
| `roles` | array[string] | 角色，如 `[publisher]` |

生成器会计算 `pubkey_ref` 指向公钥的实际指纹，与声明的 `fingerprint` 比对，二者必须一致。
同一指纹总是复用已有 handle；请求名冲突时，正式发布工具为后来者分配连续 `-01`、`-02`
后缀。所有归属校验认指纹，不认显示名。

## 投稿态（不进入 catalog）

外部贡献位于
`submissions/<plugins|templates>/<creator_fingerprint>/<package_id>/`，包含创作者签名包和
`submission.json`。该目录只接受静态检查，不是可见市场条目。维护者运行
`finalize_submission.py` 后才生成 `market.yaml`、维护者签名、作者记录和已签名 catalog。

现代正式条目使用市场拥有的 `market.yaml` overlay。overlay 可以更新市场展示与审核状态，
但 `package.manifest.json` 及其声明的作者载荷必须保持原字节。后续版本保存于
`versions/<semver>/`，overlay 指向当前版本。

## 路径约定（迁移友好）

- `description_file` / `plugin_file` / `signature_file` 全部是**相对于 catalog 基址**的路径。
- catalog 基址由应用配置 `plugins.catalog_url` 决定（默认主仓库 raw 地址）。
- 因此移动整个生态目录到新仓库/新服务后，只需改 `catalog_url`，条目内路径不变。

## 签名与验签

- 现代条目必须先验证 `catalog.json.sig`，再下载 manifest 声明的全部文件；客户端同时验证
  创作者和维护者对同一份 manifest 的签名、catalog 固定的 manifest SHA-256 以及精确文件集合。
- `signature_file` 等单文件字段只用于兼容已发布的旧版存量条目，不是新投稿的签名模型。
- 任一验签、哈希、文件集合、包 ID 或版本检查失败时，客户端必须 fail-closed 拒绝安装或加载，
  并在市场面板标记该条目不可信。
- 撤销：生态注册表 `EcosystemRegistry.revoke(package_id, version, advisory)` 记录撤回；
  重新生成 catalog 时把被撤回条目移除或标记。

## 停更及替代指引

插件、模板、组件可声明 `deprecated`：接受非空原因字符串（旧格式），或
`{reason: 非空原因, replacement: 可选条目 ID}`。替代 ID 必须指向同一目录内已存在的
同类条目，不可引用自己或形成循环。组件从 recipe 投影，模板从市场 overlay
或兼容的 template 元数据块投影。停更不等于吊销，不改变已有任务，也不自动迁移。

若接替条目当前版本已吊销、整项已吊销或已被墓碑移除，目录只保留停更原因，不再推荐该接替条目；这不阻止有效的吊销信息发布。旧模板或市场覆盖表中的 `deprecated: false` 表示未停更。


### 用受信公钥核对样本分母（只读）

普通 inventory 仅核对目录字段。对本地发布树，可运行
`python tools/catalog_inventory.py --trust-key keys/plugin_trust.pub.pem`
读取已签目录并核对受目录 pin 绑定的模板整包及固定样本原件。它分开统计标准与专项；
未知或未证样本留在未分类，不当成零业务记录。签名、整包摘要声明、样本核验、
实际宿主执行是不同层级。组件没有目录整包 pin 时显示 not_pinned，
即使目录已有配方 SHA，也不据此推断组件签名无效或已经运行。
结果不取代正式宿主安装、加载、调用、业务及最终回读证据；不改目录或公钥。

如需核对当前发布树的插件整包，可另加 `--verify-plugin-packages`（须同时指定
`--trust-key`）。结果另列 `signed_evidence.plugin_packages`：未声明整包摘要的条目
为 `not_pinned`；声明了摘要的条目须通过整包摘要、创作者签名及指定公钥下的维护者
复签检查，缺件或不符则拒绝出具本次报告。它不验证独立入口文件签名或宿主运行
（`host_execution_status: not_run`）。不加此选项时，原有签名样本核对不要求插件
文件；`--baseline` 的旧目录仍按原规则核对和比较，不追加插件整包检查。
