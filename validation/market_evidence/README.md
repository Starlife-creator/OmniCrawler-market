# 84 / 86 · 已签模板的本地样本复验（**成绩本身未签名**）

只证明某一组材料在某个宿主环境中，经内置 JSON 或 HTML 处理器提取的结果是否与固定样本金标完全一致。**不证明安装、Worker 冒烟、业务完成、线上成功率或跨平台覆盖。** 不生成成绩徽标，不修改目录、包、签名、站点或部署流程。

## 在市场仓根目录运行

需要配套主仓源码、其现有 Python 环境、Git、PyYAML 和 cryptography。以下使用 PowerShell 7；输出目录应选在两个仓库之外。

```powershell
$env:PYTHONPATH = (Resolve-Path '..\OmniCrawler\src').Path
$tool = 'validation\market_evidence\wordpress_replay.py'
python -B $tool | Set-Content -Encoding ascii "$env:TEMP\wordpress-observation.json"
python -B $tool --check "$env:TEMP\wordpress-observation.json"

# 其他条目传目录中的完整 ID，生成与复查两次都要显式指定。
$id = 'cms/market/shopify-public'
python -B $tool --template-id $id | Set-Content -Encoding ascii "$env:TEMP\shopify-observation.json"
python -B $tool --template-id $id --check "$env:TEMP\shopify-observation.json"
python -B $tool --template-id cms/market/discuz-forum
python -B -m pytest -q -p no:cacheprovider validation/market_evidence
```

主仓工作树有改动时标为 `dirty`，缺可靠身份时为 `unknown`，两者的 `host_commit` 都为空。此时只能诊断本地源码，不替代干净基线。也可将 `PYTHONPATH` 指向由主仓本地 Git 归档解出的 **已知可信** 快照内的 `src`，两次命令均显式传 `--host-commit <完整40位提交>`，测试时另把该值传入 `OMNI_EVIDENCE_HOST_COMMIT`。不会按目录名猜版本。快照方式会与该提交重新在内存生成的 Git 归档逐文件、逐字节核对 `src/omnicrawler`、`uv.lock`、`pyproject.toml` 和主仓市场公钥；多余文件也不接受，故使用 `-B` 避免生成字节码。此核对不是运行陌生 Python 源码的安全沙箱。

默认仍是 WordPress REST，命令和原单正例格式不变。适配器脚本本身也是绑定条件，新旧摘要不同不会自动通过。要复核旧观察，请用当时的市场仓（例如 `51d68e5`）、相同主仓版本和平台；也可用新版另做观察，两者分开保存。`--check` 不接收回执指定的路径、代码或执行器，不会自行切换模板。

## 如何判读结果

| 结果 | 含义 |
| --- | --- |
| `observation.checks.fixture_replay=passed` | 正例通过；若有配套确证空集，两例均通过。 |
| `failed` / `error` | 记录或空集证据不匹配 / 执行器报错。配套样本还会单列 `positive_case` 和 `confirmed_empty_case`；正例失败时后者为 `not_run`。 |
| 顶层 `status=specialized_required` | 已验签但需专项执行器，不用内置处理器凑成功。包括 Open-Meteo、arXiv OAI、GTFS ZIP 与站点模板；不代表其独立验证脚本不存在。 |
| 顶层 `status=missing_sample` | 缺必需样本文件，不代入旧样本或推断为空。 |
| 顶层 `status=rejected` | 例如未知条目或未签候选、签名/主仓/回执失配、输入非法，不能认定成功。 |

只有实际样本成功或成功复核才返回退出码 0。核对时先看退出码，再看签名、分项状态及分母。不能把出错、拒绝或缺专项执行器当成成功的 0 条。

以 `cms/market/shopify-public@2.0.1` 为例，正例和 `sample/cases/confirmed_empty/` 各有描述、正文、金标三文件，连同模板共核对七个签名输入。正例 2/2 与配套空集分开记；后者为一个确证空集用例，不算新增业务行。必须同 URL、同参数，金标为 `[]`，且宿主提取器**明确确认集合合法且为空**才通过。返回零条但未确认、解析错误或模拟超时均不能通过。没有声明配套样本的模板不补造负例；不接受把真实线上错误当成已证空集。

## 数据口径

1. 显式使用主仓公开信任根，经市场 `catalog_lib.signing` 核对目录原始字节和所选模板整包创作者签名及维护者复签。逐一核对模板、样本描述、正文、金标四个文件在签名清单中的 SHA-256。未签 eForms 样例不能冒充已上架条目。
2. 复用主仓 `market_template_trial.preview_sample`，再次核验整包与宿主兼容性，在 `TemplateCatalog` 和 `verify_fixture` 原入口执行，不写推荐历史。WordPress REST 1.2.0 的分母为 **2 条金标记录**，比较整个有序结果及规范化摘要；不是 2 次联网请求，不能推出全站正确率。文件字节摘要与解析后规范化摘要是两种不同口径。
3. 仅输出结构化白名单：条目标识、包与输入摘要、目录和宿主身份、锁摘要、平台、处理器、状态、行数及时间。宿主锁仅证明该文件字节，不代表所有已安装依赖均与锁一致。`fixture_elapsed_ns` 只计一次 `preview_sample` 调用，含其内部验签及实际执行的配套样本，不含外围目录验签和环境核对；与只计处理器的旧脚本口径不同，不能用作吞吐基准。
4. `--check` 会在本机重跑，核对摘要、当前入口、绑定范围与完整分母；过期、未来日期或结果失败均拒绝。原观察的时间戳、耗时是自报，无法追认。可重算的摘要只用于发现损坏。任何输出都不授予可信徽标，不能把模板签名挪作运行成绩签名。

## 后续静态页接入边界（本段未实施）

- 将来成绩另签独立索引，网页和客户端共用验签与绑定规则。包版本、清单摘要、实调提供者、宿主、平台、任务、样本、权限及时效均要匹配。区分自报与独立复测，签名只说明来源。组件须绑定已验签配方及实际下载构件，不能用配方摘要冒充整包或业务运行。
- 复用 `tools/discovery/build.py` 的目录先验签门禁，在 `_pages.py` 既有卡片、详情分栏显示安装、入口存在、Worker 冒烟、固定样本、业务回放与联网；无证、过期、失配、失败只显示对应事实。坏成绩不授标，坏目录拒绝构建。
- 新增可更新成绩目录时，同步覆盖部署和校验工作流触发路径及 `test_discovery_deploy_scope.py`。公开前另审授权范围、样本分母、错误/缺失/重复、脱敏失败例和资源口径。这里的本地观察不发布。
