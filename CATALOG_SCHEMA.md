# Catalog Schema（`catalog.json`）

`catalog.json` 是插件市场的**索引文件（派生物）**。应用端的「市场面板」读取它，向用户展示
可安装插件，并据此下载、验签、安装。

> ⚠️ **不要手改 `catalog.json`**。它是 `tools/generate_catalog.py` 从
> 现代 overlay `plugins/<id>/market.yaml`（每个插件一个，正式条目元数据源）与
> `templates/<id>/template.yaml`（每个模板一个）聚合生成的。旧版单文件轨遗留的
> `plugin.yaml` 仅作历史兼容，不再是现代条目数据源。修改元数据
> 请编辑对应的 overlay YAML 后运行 `python tools/generate_catalog.py`。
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
| `sequence` | int | 单调递增目录版本号（每次生成更新）。客户端防重放：拒绝接受 sequence 回退的 catalog |
| `tombstones` | array | **可选**（仓库根存在 `tombstones.json` 时输出）。已下架条目 `[{id, removed_at, reason}]`；与现存插件/模板目录冲突会被生成器拒绝（下架条目不得在线）。应用端据此给出"已下架"提示而非静默缺失 |
| `official_publishers` | array | **必填**（生成器写死来源 `catalog_lib/common.py::OFFICIAL_PUBLISHERS`）。官方认证作者名单 `["starlife", ...]`（维护者 2026-09-22 拍板，首位即维护者本人；新增官方作者在该常量追加）。应用端将条目的 `publisher` 与名单比对：命中即「官方」徽章。★ 名单随 catalog 签名发布、不可篡改；与「已审核」（流程状态，`maintainer_package_signature_file`）是两个独立维度（M5），**非互斥** |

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
| `package_manifest_sha256` | string | 现代包必填 | catalog 固定的 manifest SHA-256 |
| `tags` | array[string] | | 标签，便于检索 |
| `updated_at` | string (date) | | 最近更新日期 |
| `homepage` | string (URL) | | 插件主页（可选） |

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

组件是**第三分支**（插件 / 模板 / 组件）。它与前两者的根本差别：**市场不托管组件字节**，
条目里没有包文件、没有包哈希，只有「配方自身的摘要」与「上游构件清单」——
客户端据此判断「我装的是不是审查过的那份声明」，再自己去上游拉构件并核 sha256。

条目由 `tools/catalog_lib/build.py::_entry_from_component_recipe` 从
`components/<分类>/<id>/recipe.json` **纯函数**派生（分类子目录与扁平的
`components/<id>/` 都支持，用 `rglob` 扫描）。因此 `catalog.json` 的 `components[]`
与配方字节是**强绑定**的：改配方任意字节 ⇒ `recipe_digest` 变 ⇒
`tools/generate_catalog.py --check` 因「catalog.json 与源不一致」判红。
（★ 2026-12-05：`validate.yml` 的 push / pull_request `paths` 已补 `components/**`；
此前 `components-runnable.yml` 只跑「配方能跑」校验、**不跑** `--check`，
所以配方与 catalog 不同步时 CI 不报告、发现页继续展示旧数据。）

### 必填字段（36/36 条目实测全有）

| 字段 | 类型 | 来源 | 说明 |
|------|------|------|------|
| `id` | string | `recipe.json` 所在**目录名**（不是 recipe 内的键） | 组件唯一 ID；重复 ID 生成器直接报错（禁止静默覆盖）。条目按 `id` 升序排列 |
| `name` | string | `recipe.description`，缺失回落 `id` | 展示名。实测 36/36 均不等于 `id`（即全部来自 `description`） |
| `version` | string | `recipe.version` | 组件版本（实测 36 条全为 `1.0.0`）。recipe 缺该键 ⇒ 生成失败 |
| `publisher` | string | `creator.identity` 的 `username`/`name`；缺失或不可解析记 `unknown` | 发布者（实测 36 条全为 `starlife`） |
| `kind` | string | `recipe.kind`，缺省 `wheel-pack` | 组件种类：`wheel-pack` / `data` / `native`。显式声明后客户端不必靠「有没有 `entry.runner`」推断类型（v1.0.14 曾把纯数据组件误当 Wheel-Pack 去 run）。实测 `wheel-pack` 35 + `data` 1 |
| `recipe_file` | string | 生成器计算 | 配方相对 registry 根的路径（POSIX 分隔符）。层级不固定（分类子目录），故**不能**写死 `parents[N]` |
| `recipe_digest` | string (hex64) | 生成器计算 | `sha256(json.dumps(recipe, sort_keys=True, ensure_ascii=False, separators=(",", ":")))`。**稳定排序后哈希**，与文件 mtime / git 时间无关 ⇒ `--check` 可复现。客户端据此核对「装的是不是审查过的那份声明」 |
| `platforms` | array[string] | `recipe.platforms` | 支持平台。recipe 缺该键 ⇒ 生成失败 |
| `architectures` | array[string] | `recipe.architectures` | 全局支持架构。recipe 缺该键 ⇒ 生成失败 |
| `python_abi` | array[string] | `recipe.python_abi`，缺失记 `[]` | ABI 声明。重型 C 扩展与解释器版本强耦合，客户端据此在**下载前**就判断「这台机器装不了」。实测 35 条非空、1 条为空（纯数据组件） |
| `provides` | array[string] | `recipe.provides`，缺失记 `[]` | 该组件**提供**哪些能力（点分名，如 `convert.locale` / `ocr.paddle`）。与插件的 `requires_components` 对上才能判断「装了没装」——两个字段语义不同、不可互换 |
| `platform_architectures` | object | `recipe.platform_architectures`，缺失记 `{}` | 平台 × 架构的**细粒度**覆盖，表达「某平台只支持部分架构」（实测 paddlepaddle 的 macOS 轮子只有 arm64）。全局 `architectures` 表达不了这件事。实测 35 条为空对象 |
| `entry` | object | `recipe.entry` | 入口声明。recipe 缺该键 ⇒ 生成失败。实测子键：`path` 36/36、`protocol` 36/36、`engine` 36/36、`runner` 35/36、`module` 35/36（`data` 类组件无 `runner`/`module`） |
| `artifacts` | array[object] | `recipe.artifacts` | 上游构件清单，**至少一个**，逐条必须带 64 位 hex `sha256`（否则生成失败——没有 sha256 就无法校验来源）。每项：`source`（`remote` / `builtin`，缺省 `remote`）、`url`（`remote` 时）或 `builtin_path`（`builtin` 时，**没有 url**）、`sha256`、`size`。实测 335 个构件全部 `remote`，单条目 1～95 个 |
| `declared_total_bytes` | int | `sum(artifact.size or 0)` | 声明总大小：让客户端在**下载前**展示「要拉多少」，而不是装到一半才发现 |

### 可选字段（存在对应文件时才输出）

| 字段 | 类型 | 出现条件 | 说明 |
|------|------|------|------|
| `description_file` | string | 同目录存在 `listing.md` | 功能说明相对路径。实测 36/36 全有 |
| `package_manifest_file` | string | 同目录存在 `package.manifest.json` | 创作者签名的规范整包 manifest 路径。实测 36/36 全有 |
| `creator_package_signature_file` | string | 同目录存在 `package.manifest.creator.sig` | 创作者对整包 manifest 的签名。实测 36/36 全有 |
| `creator_identity_file` | string | 同目录存在 `creator.identity` | 创作者身份（`publisher` 的取值来源）。实测 36/36 全有 |
| `creator_signature_file` | string | 同目录存在 `creator.sig` | 兼容轨：单文件创作者签名（旧版工具可能产出），存在就一并记录。实测 36/36 全有 |

签名轨**与插件/模板用同一组契约键名**，不另造一套。组件条目**没有**
`maintainer_package_signature_file` / `package_manifest_sha256` /
`creator_fingerprint` / `signature_file` / `signature_algorithm` ——
组件不走整包发布双签与 `(id, creator_fingerprint)` 去重键那一套
（市场不托管字节，维护者背书落在 catalog 签名与组件能跑闸门上）。

### 派生字段（★ B4-8 新增，判据见该任务）

以下两个字段**当前 catalog 中 0/36 存在**，由 B4-8（组件卡片）引入。它们必须是
**纯函数派生**（不得用 git 时间或文件 mtime，否则 `--check` 每次漂移），
且必须**先**在本节登记契约，再由生成器实现：

| 字段 | 类型 | 派生来源 | 说明 |
|------|------|------|------|
| `summary` | string | `listing.md` 的 H1 之后第一个非空段落 | 一句话功能摘要。**B4-8 派生，判据见该任务** |
| `category` | string | `recipe_file` 的分类目录名（`components/convert/roman` → `convert`） | 市场业务分类，仅用于展示与检索。**B4-8 派生，判据见该任务**。当前发现页拿 `entry.engine` 当分类，会产生 `generic` / `paddle` 这类伪分类 |

★ `updated_at` **刻意不给组件编造**：实测 36/36 无该字段，而 `--check` 要求可复现，
用 mtime / git 时间必然漂移；要补就得重签全部 36 个组件包。

### 与门禁的关系

- `tools/generate_catalog.py --check`：`build_catalog` 重新派生 `components[]` 并与
  磁盘 `catalog.json` 逐键比对（只排除顶层 `generated_at` / `publisher` 两个参数项），
  **配方字节改动必然判红**。
- `.github/workflows/components-runnable.yml`：只验「配方声明可从构件字节推导」+ 真实装配运行，
  **不跑** `--check`。两者互补，不互相替代。
- `tools/check_component_recipes.py`：配方自洽（平台 / 架构 / ABI / 依赖闭包 / 入口路径）
  的静态校验，真源在主仓 `OmniCrawler/tools/gates/check_component_recipes.py`。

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
