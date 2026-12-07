# 贡献插件与模板

市场采用“先形成可私下分享的创作者签名包，再自主选择是否投稿”的流程。贡献者只提交
`submissions/`，不直接修改 `plugins/`、`templates/`、`authors/`、`catalog.json` 或任何
维护者签名。发布目录属于维护者发布态。

## 一份包，两种去向

完成制作后，插件或模板目录已经包含：

- `package.manifest.json`：规范 JSON，记录包类型、ID、版本、创作者指纹和所有载荷哈希；
- `package.manifest.creator.sig`：创作者对整个 manifest 的 ed25519 签名；
- `creator.identity`：公开身份和公钥；
- `plugin.py` 或 `template.yaml`、`listing.md` 及其他被 manifest 覆盖的文件。

此时目录已经可以直接发给其他用户。接收方会看到来源、指纹、权限和域名，确认后安装；
私下分享不等于市场审核。也可以用同一目录创建 Draft PR，不需要重新打包。

## 正规投稿流程

1. 在 OmniCrawler 的市场首页创建/选择插件或模板，填写说明并点击“完成并签名”。
2. 本地验证整包签名，先按需私下测试。
3. 选择“投稿市场”，阅读权限、域名、公开内容和 DCO 提示。
4. 明确勾选 DCO 后，由应用创建带 `Signed-off-by` 的 Draft PR。
5. PR 中只能新增或更新：
   `submissions/<plugins|templates>/<creator_fingerprint>/<package_id>/`。
6. CI 只做规范 JSON、签名、哈希、路径、静态 AST/YAML、凭据泄漏和 DCO 检查；
   **不会 import 或执行投稿代码**。
7. 维护者人工审核准确的 manifest 哈希、代码、最小权限、域名、依赖、许可和说明。
8. 维护者用冷私钥复签同一个 manifest，生成市场元数据、稳定市场用户名和已签名目录。
9. `publish-check` 要求每个可见条目都有维护者整包签名，且 `catalog.json.sig` 有效后才可发布。

CLI 的模板投稿必须显式加入 `--accept-dco`；不想创建 PR 时使用 `--no-pr`，生成的仍是
可私下分享的创作者签名包/投稿目录。

### 本地从零起草，或只验证自己的投稿

在市场仓库根目录用已安装 PyYAML 的 Python 运行下列命令，无需私钥或联网。它们创建**未签名的源码草稿**，
默认写入 Git 忽略的 `market-drafts/`，也可用 `--out` 指定一个尚不存在的目录：

```bash
python tools/new_submission.py plugin demo-source "演示来源" 1.0.0 --summary "说明入口请求的用途"
python tools/new_submission.py template social/market/demo "演示模板" 1.0.0 --summary "说明模板适用的数据"
```

插件草稿是 `subprocess` 契约 2 的 `source`：`handle("source.seed", payload)` 默认返回
`{"requests": []}`。模板草稿同样没有预设种子。**编辑后不要重新创建目录**。
可用同一套静态检查只读复检指定草稿；若使用了 `--out`，把示例路径换成实际目录：

```bash
python tools/check_draft.py "market-drafts/plugins/demo-source"
python tools/check_draft.py "market-drafts/templates/social/market/demo"
```

退出码 0 只表示这个草稿的入口、元数据等通过了脚手架的 AST/YAML 静态检查，不表示
业务测试通过、已采集到数据或已获准投稿。它不导入插件、不运行测试、不生成签名。
宿主同步调用 `handle(operation, payload)`，两个实参都按位置传入。`def handle(operation, *, payload)`
即使写了正确的 `source.seed` 分支，也接不到这次调用。草稿及投稿检查会指出普通函数的
定义行和不匹配原因；可改为 `def handle(operation, payload)`。若用装饰器改变调用方式，
静态检查不会执行它，须自行测试最终入口。

例如，在同一个 `source` 块里写了两个 `params`，宿主读取时只会保留后一组。
草稿自检会指出两处键的行、列；请将参数合到一个 `params` 下再复检。不同映射里的同名键、
用 YAML `<<` 继承默认设置后显式覆盖某一项，都不算重复。
插件和模板若声明 `compatible_core`，逗号分隔的条件须**同时满足**，不是任选其一。
例如 `>1.3.0,<=1.3.0` 没有可用版本，会在本地复检时报错；如果目的是仅支持
1.3.0，就写 `==1.3.0`。同一版本的预发布早于正式发布，`1.3.0-rc.2` 早于
`1.3.0-rc.10`。静态区间有解不表示对应的宿主版本已发布或已经过运行验证。

如检测到已有 manifest、签名或投稿文件，不会退回草稿模式给出通过结论。
补全业务逻辑和测试后，通过上面的创作者流程签名并生成投稿目录；不要把原始草稿直接提交。

只验证一个已生成的**投稿目录**时，用 `--submission` 指定它（这里替换 `{创作者指纹}`）：

```bash
python tools/validate_submission.py --submission "submissions/plugins/{创作者指纹}/demo-source"
```

模板同理，保留 ID 的层级，例如 `submissions/templates/{创作者指纹}/social/market/demo`。
路径相对 `--registry` 指定的市场根目录，也可用绝对路径。单包模式使用与批量相同的
验签和载荷检查，只报告所选包；目录不存在或不完整时退出失败。省略 `--submission`
仍是 CI 的批量扫描，只查找包含 `submission.json` 的目录，不能用它的成功退出证明某个草稿已投稿。

## 身份与重名

- 身份归属只认 ed25519 公钥指纹，不认用户名。
- 本地用户名允许在不同设备、不同用户之间重复。
- 首次正式发布时，市场按指纹分配稳定 `market_handle`。若 `alice` 已被其他指纹占用，
  后来者依次得到 `alice-01`、`alice-02`；同一指纹再次发布沿用原 handle。
- 维护者不能改写创作者签名中的包 ID，也不能把现有 ID 转给另一把密钥。冲突时作者需换 ID
  后重新签名。

## 更新已有包

- 使用拥有该包的同一创作者密钥重新签名；
- 版本必须是 SemVer，并严格高于市场当前版本；
- 新版保存到 `versions/<version>/`，不会覆盖旧版创作者签名字节；
- 市场 overlay 和签名目录切换到通过复核的新版本；旧版仍由 Git 历史和版本目录保留；
- 降级、同版本覆盖、换密钥接管均会被发布工具拒绝。

## 改展示文案：只改 `market.yaml`，不要改 `plugin.py`

`market.yaml` 是**市场侧 overlay**，**不在** `package.manifest.json` 的 `files` 清单里
（实测 `document-workbench` 与 `academic-paper-downloader` 的签名清单均未声明它）。
因此它是展示文案的**唯一真源**：

- 首次发布时，`tools/finalize_submission.py` 优先用投稿的 `market_metadata.summary`
  写入 `market.yaml`，缺省才用插件的 `description`。后续只改展示文案无需重签创作者包，
  但发布更新的目录仍要由维护者签名。
- `plugin.py` 里的 `description` 只做**技术兜底**，不承载营销文案。

### 为什么这条值得单独写一节

两条路的成本差不是「麻烦一点」，而是**装得上 / 装不上**：

| 改动 | 必须做的步骤 | 漏一步的后果 |
| --- | --- | --- |
| 改 `plugin.py`（含 `description`） | 升版、创作者重签；按正常审核及维护者复签流程更新 manifest 路径和 `package_manifest_sha256`，再生成并签名目录 | 市场门禁或客户端安装拒绝 |
| 只改 `market.yaml` 的展示字段（`summary` / `tags` / `category`） | 重新生成并签名 `catalog.json` | 线上仍显示旧文案，或目录验签失败 |

提交 `9b81c84` 曾漏同步 `market.yaml` 里的 `package_manifest_sha256`，直到客户端
安装才发现。现在可在市场仓根目录运行只读检查 `python tools/generate_catalog.py --check`：
对声明了 `package_manifest_file` 的插件和模板，它会核对该文件**原始字节**的 SHA-256，
并比对包类型、ID 和版本。若目录与文件摘要不符，报错会给出条目、版本、路径和两边的摘要。
先确认该版本指向人工审核过的文件，不要直接复制报错里的摘要。上述检查不会写回条目，
也不取代创作者、维护者或目录签名。没有声明整包路径的旧条目沿用原检查，不推测 manifest 位置。

**结论**：要改插件在市场上显示的一句话、一个标签，就改 `market.yaml`；
只有确实要改运行时行为或签名载荷时，才去碰 `plugin.py` 并走[已有包更新流程](#更新已有包)。

### 附带陷阱：`plugins/<id>/` 根目录可能是**冻结的历史签名包**

部分插件的 `plugins/<id>/` 根目录仍留着一份**旧的、已签名的**版本载荷，而线上内容在
`versions/<当前版本>/`。例如 `plugins/academic-paper-downloader/` 根目录同时有：

- `package.manifest.json`（版本 `0.3.0`，带创作者与维护者整包签名）；
- `plugin.yaml`（版本 `0.6.4`）、`plugin.py`、`listing.md`（描述 0.3.0 时代的三层降级 /
  Layer 3 机构代理 / 浏览器兜底，而 0.9.0 已全部移除）。

`catalog.json` 实际指向 `versions/0.9.0/listing.md`，**线上没有错**；但根目录这些文件
看着像「当前文案」，改错文件就会发出过期内容。

**这些字节不能随手删或改**：`listing.md`、`plugin.py`、`plugin.yaml` 都列在根目录那份
`0.3.0` 签名 manifest 的 `files` 清单里。删除或改写会让该签名包的文件集合 / 哈希与清单
不再一致。要动它需要维护者决定（重签或整体退役），不是文案改动的一部分。

判断口径：**看 `catalog.json` 里该条目的 `description_file` / `plugin_file` /
`package_manifest_file` 指向哪里**，那里才是要改的文件。

## 插件审核要求

- `PLUGIN_METADATA` 必须是可由 AST 字面量读取的映射；
- 默认 `execution_mode: subprocess`；`in_process` 属于高风险申请，需说明不可替代性；
- `permissions`、`domains`、`input_files` 和依赖只声明实际需要的最小集合；响应正文权限
  `responses:payload` 必须与元数据读取分开说明；
- 调用新版宿主代理时声明 `required_capabilities`；使用持久状态时声明正整数
  `state_schema_version`，并说明迁移与留存策略；
- 市场界面只能使用 `view` 声明式组件。`resources:read`、`surfaces:background`、
  `render:local` 与 `render:scripted` 必须逐项说明；脚本渲染不能与静态快照合并成一个授权；
- 插件许可必须属于仓库允许的 SPDX 列表；
- `listing.md` 说明功能、数据去向、权限理由、兼容版本、许可和限制。

## 模板审核要求

模板与插件同步走整包签名、投稿、维护者复签、目录签名和更新规则。模板还必须：

- 使用安全可解析的 YAML，`template.id`、`template.version` 与签名 manifest 一致；
- `template.domains` 只写小写主机名，不含协议、路径或通配符；
- 固定 HTTP(S) seed 的主机必须被 `template.domains` 覆盖；
- 凭据只用 `secret://name` 引用，绝不提交明文；
- 对第三方数据源写明服务条款、频率限制、是否需要 API Key 和数据许可。

### 示例：区分 USGS 地震模板的现有输出与离线地理试点

现有 `environment/market/usgs-earthquakes` 请求 GeoJSON，但只将
`event_id`、`magnitude`、`place` 和 `time_ms` 提取为记录。可填的是起始日期和
最小震级；源数据有几何信息，不等于模板已输出经纬度、支持按区域筛选或提供地图。

若要评估空间关联，先用自制的本地 `FeatureCollection` 做独立试点，不请求 USGS：
给一个 `Point` 指定 `coordinates: [139.5, 35.5, 12]`，另一个事件保留 ID、
但设 `geometry: null`、`properties.mag: null`。验收时，第一条应读为经度
139.5、纬度 35.5、深度 12 千米；第二条可保留为无坐标事件，不得落到 (0, 0)
或计作零震级。以事件 ID 关联，`properties.time` 保留毫秒单位。
这是未发布的候选方案，不是模板功能；真要新增字段，另行走模板版本和签名审核流程。

## 离线自查纯数据组件的配方

对词表、语言包等 `kind: data` 组件，用市场仓库的静态工具检查自己的配方目录：

```bash
python tools/check_component_recipes.py --root "/path/to/my-component"
```

目录内应有 `recipe.json`。在顶层用非空的 `provides` 列出能力（例如
`["text.lexicon"]`），插件才知道可以用它满足哪项需求。通用数据文件要声明
`size`。支持平台列在顶层，不要给数据构件单独标 `platforms`；不需要 wheel
文件名或 `deps.lock.json`。
如果已有 `package.manifest.json`，检查还会核对其中列出的本地文件和摘要。
请一起处理输出中的能力、清单和数据构件问题；退出码 0 仅表示这些静态检查通过，
不代表已经验签、下载、安装或运行。

## 离线自查 wheel-pack 组件的依赖快照

对于 `wheel-pack` 组件，同一条配方检查还会核对 `deps.lock.json`。若只想检查依赖快照，
可运行 `python tools/component_deps_lock.py --recipe "/path/to/my-component/recipe.json" --check`
（只读、离线；不要省略 `--check`）。清单里的每个发行包必须有自己的 wheel 文件名：
例如 `demo_widget_extra-1.0-py3-none-any.whl` 对应 `demo-widget-extra`，不能代替
`demo-widget`。大小写和名称中的 `-`、`_`、`.` 不造成误报。先核对配方列出的构件和依赖，
不要为了消除缺包提示而从快照中删包。该检查不重新解析上游依赖，也不代表已下载构件或能在目标平台运行。

## DCO

所有 PR 中的提交必须包含 `Signed-off-by`。这表示你同意 Developer Certificate of Origin，
确认自己有权提交这些内容。GUI/CLI 只在你明确确认后自动加入 sign-off；也可手动使用：

```bash
git commit --signoff
```

## 维护者发布命令

外部 PR CI 不接触冷私钥。人工审核后，维护者在受控环境运行：

```bash
python tools/finalize_submission.py submissions/plugins/<fingerprint>/<id> \
  --reviewed-manifest-sha256 <人工核对的完整哈希> \
  --maintainer-key <冷存储私钥路径>
```

模板使用对应的 `submissions/templates/...` 路径。工具会验证投稿、保护作者归属和版本单调性、
复签整包、生成并签名 catalog、写透明日志，最后执行严格发布检查。
