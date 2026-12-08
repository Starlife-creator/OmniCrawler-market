# 模板候选：复验与发布边界

候选目录为 `candidates/templates/<ID>/<版本>`，不改写正式目录、历史版本、catalog 或已有签名。新模板仅为源码候选。使用和宿主一致的 Python 测试环境，从市场仓根目录运行：

```sh
PYTHONPATH=/path/to/OmniCrawler/src python -m pytest -q validation/templates/test_template_candidates.py
```

测试对候选创建临时测试身份，实际经过双签整包安装、安装后复验、内置固定样本复验、篡改拒绝。随后用限定在回环地址的 Pipeline 读取 SQLite、JSONL、CSV；该阶段不访问真实网站，不证明公开市场已发布或已用正式密钥验证。

| 当前目录 ID | 本次候选 | 变更/迁移 |
|---|---|---|
| cms/market/shopify-public | 1.0.0 → 2.0.0 | HTML 集合巡览改为指定 JSON 接口的逐商品快照；`collection_url` 应改为明确的 `products_url`。不自动覆盖原任务。 |
| cms/market/discuz-forum | 1.0.0 → 2.0.0 | `forum_url` 现读单页真实主题行和计数，不用网页摘要冒充帖子、不继续访问详情页；不假设所有皮肤可用。 |
| cms/market/drupal-jsonapi | 1.1.0 → 2.0.0 | 保留 `site_url`，明确要求 `content_type`；旧说明中的 `bundle` 单独提供会在发请求前报缺参数。 |
| cms/market/wordpress-rest | 1.1.0 → 1.2.0 | 保留现有列，补实际承诺的字段、Feed 链接和来自 UTC 响应字段的发表时间。 |
| sites/market/dblp-publications | 1.0.1 → 2.0.0 | 显式偏移窗口（不是自动抓完整结果集）。`first` 缺省为 0，最后一批起始偏移 `last_offset` 为**必填**；清楚区分单批与多批。 |
| sites/market/npm-registry / sites/market/pypi-packages | 各 1.0.0 → 1.0.1 | 保留原提取逻辑；加入固定样本，并准备从单文件验签入口迁移为有样本的完整包。 |

### npm、PyPI 的授权后迁移核对

1. 在获准发布前，不改旧 1.0.0；它当前通过历史单文件路径安装，不是未签名。旧包清单不包含新样本，不能挪用其签名。
2. 由维护者通过既有版本化工具从新候选生成完整包。manifest 的 files 要包括 listing.md、template.yaml、creator.identity 及 sample 下三个文件；校对包类型、版本、ID、指纹。
3. 新目录项指向同一版本目录的 template_file、description_file、signature_file、package_manifest_file 和两种 package_signature_file，且 manifest 摘要一致。用清洁目录安装，验证双签、样本与说明读回，破坏一个样本字节必须拒绝。
4. 发布许可、发布签名、公网回读和已发布安装包验证另行进行。此处没有签署或发布任何真实包。

在支持正常 Linux 严格 worker 的环境另跑以下回归。不设置降级、跳过或 mock；若环境不支持，失败应归入「环境阻塞」，不能计通过。

```sh
PYTHONPATH=/path/to/OmniCrawler/src python -m pytest -q validation/templates/strict_template_combos.py
```

此脚本使用当前市场的已签名天气、GTFS 静态 ZIP 与 Stops 模板及其依赖。天气分别测试实际逐时值、空集和错列长；GTFS 回读下载到磁盘的合成 ZIP，解析站名逗号、前导零、空坐标，再验缺插件、坏表头及不齐行拒绝整份输入。

集成包含 feed-builder 1.0.2 候选时，此命令还会以临时测试密钥安装 WordPress 与 Feed 候选，验证两个独立内置导出、附加 Feed 的正文、链接及显式 UTC/缺时间两种情形。若只复验正式市场的天气和 GTFS，传 `-k "not wordpress"`；反过来单项使用 `-k wordpress`。测试密钥不离开临时目录，未公开发行。

### 两份未签候选：明确空列表与结构错误

在配套源码上，Shopify 的 `{"products":[]}` 和 Discuz 标准空态都成功、零行，不污染字段健康基线。错误对象、缺键、对象数组里混入 null，或没有可识别主题/空态的皮肤均在提取阶段失败，保留具体原因并不输出部分结果；主题和空态同时出现也属于矛盾。普通模板的旧提取口径未变。本页合法空不等于整个站点为空。

候选中的 `template.min_core_version: 1.3.1` 和 `compatible_core: ">=1.3.1"` 已固定。将来正式签发时必须保留签名目录中的同一范围。应用 1.3.0 原发行版会展示兼容信息，却不会据此阻止安装或渲染；新的市场声明不能给已安装的旧程序补上门禁。旧用户先升级，或保留 1.x。候选中完整的列表契约只在 1.3.1+ 上受支持。

使用受控真实宿主代码来区分“声明兼容”和“实际检查”，不能只改报告的版本号。例如检出原始 `v1.3.0` 的 `src/`，在配套 1.3.1 的环境中运行：

```sh
OMNI_TEST_TAG_130_SRC=/abs/original-v1.3.0/src PYTHONPATH=/abs/host-v1.3.1/src \
  python -m pytest -q validation/templates/test_template_candidates.py
```

跨版本用例通过历史版本的共享安装/渲染 API（当时没有 `templates install`），明确记录它**会接受**声明最低 1.3.1 的临时签名候选；现代用例走真正的 CLI、实际读取的宿主版本及安装后验签。所有密钥都只在测试中临时生成，这不是正式市场签发或跨平台安装包验收。未提供旧源码时专用两项记为 skip。

要核对某个正式市场快照中**当前**每套模板的 CLI 安装、安装后签名及包内 ID/版本，可用独立信任的宿主公钥：
```sh
PYTHONPATH=/abs/host/src python validation/templates/verify_installed_catalog_cli.py \
  --market . --trusted-key /abs/host/configs/plugin_trust.pub.pem --report templates-cli.json
```
每套模板使用全新临时项目。该报告不能替代样本提取或真实网站的业务产物。目录构建也会拒绝把支持范围写得比签名模板本身更宽；使用列表结构契约的模板最低宿主不得低于 1.3.1。
