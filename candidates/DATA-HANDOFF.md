# 数据插件候选交接清单

**本目录不是线上市场。** 官方市场基线 `1ec0953016dd83193de09cfd0b4d5071771603ca`，宿主基线 `5da9a17a7cb5a62481d6a0085ff0cca0cbf2ddb4`。下列 11 项只新增未发布候选，未动原目录、签名、目录序列及正式信任根。

|插件|正式基线入口（以 catalog.json 为准）|候选目录（包含 plugin.py、plugin.yaml、listing.md）|修复|离线严格子进程代表用例|
|---|---|---|---|---|
| `csv-to-records` | 1.0.2 · `plugins/csv-to-records/versions/1.0.2/plugin.py` | `candidates/plugins/csv-to-records/1.0.3/` | 带引号换行的 TSV（自动分隔） | 默认 processor 输出两条，保留编号和字段内换行 |
| `record-merge` | 1.0.0 · `plugins/record-merge/plugin.py` | `candidates/plugins/record-merge/1.1.0/` | 复合键分量和字段冲突来源 | 默认 processor 返回两组，不把带竖线的不同组合合并，采用来源 B |
| `xml-to-records` | 1.0.1 · `plugins/xml-to-records/versions/1.0.1/plugin.py` | `candidates/plugins/xml-to-records/1.0.2/` | 不同命名空间同名属性 | processor、parser 都保留两个带 URI 的属性和值 |
| `export-jsonl` | 1.1.0 · `plugins/export-jsonl/plugin.py` | `candidates/plugins/export-jsonl/1.2.0/` | 标准 JSON、运行范围和原子工件 | 真实 exporter 将本次运行 105 行分页写入 1260 字节文件，不混入另一次运行 |
| `feed-builder` | 1.0.1 · `plugins/feed-builder/versions/1.0.1/plugin.py` | `candidates/plugins/feed-builder/1.0.2/` | 不伪造坏日期；保留 WordPress URL、UTC 和正文 | 真实 exporter 交付 1 条；坏日期的 processor 不输出伪时间，另报 warnings |
| `academic-paper-downloader` | 0.9.0 · `plugins/academic-paper-downloader/versions/0.9.0/plugin.py` | `candidates/plugins/academic-paper-downloader/0.9.1/` | 以宿主请求的元数据和 options 读取 DOI/设置 | 缺 DOI 的严格调用在发起请求前拒绝；正向下载未测 |
| `html-to-text` | 1.0.1 · `plugins/html-to-text/versions/1.0.1/plugin.py` | `candidates/plugins/html-to-text/1.0.2/` | 实际响应 charset 和显式 encoding | 按 Shift_JIS 解码，产出「東京」 |
| `microdata-to-records` | 1.0.0 · `plugins/microdata-to-records/plugin.py` | `candidates/plugins/microdata-to-records/1.0.1/` | item_type 选项贯穿两个角色 | processor 和 parser 都只保留 Product，排除其他类型 |
| `text-dedupe` | 1.0.1 · `plugins/text-dedupe/versions/1.0.1/plugin.py` | `candidates/plugins/text-dedupe/1.0.2/` | 阈值 0 是有效参数 | 仅相同样本标重复；校验差一位的样本保持独立 |
| `url-canonicalizer` | 1.0.1 · `plugins/url-canonicalizer/versions/1.0.1/plugin.py` | `candidates/plugins/url-canonicalizer/1.0.2/` | 保留输入、业务键、IPv6；用记录来源补缺省键 | 真实 transformer 在没有 url 字段时由 source_url 产生 _url_key，不生成空 url |
| `robots-preflight` | 1.0.1 · `plugins/robots-preflight/versions/1.0.1/plugin.py` | `candidates/plugins/robots-preflight/1.0.2/` | 离线规则的路径大小写和无法判断状态 | 合成规则的允许值分别为 false / true / null；不替代宿主抓取策略 |

## 证据与如何复验

- 离线 Linux 客体中，Landlock ABI 6、非 root 普通用户，使用两个当场生成的临时签名身份，对独立复制的候选包做真实双签、包清单验证、严格注册，再由宿主的实际默认 worker 调用入口。矩阵 11/11 对自定义断言通过，不代表插件的所有功能已测，更不代表已正式发布。旧宿主缺 Landlock 时的诊断结果不冒充此结果。

- fixture/drivers: `tools/run_data_candidate_strict.py`；用本次源码宿主和已安装的运行依赖（含 PyYAML、cryptography）从市场仓执行：
  `PYTHONPATH=/path/to/omnicrawler/src python tools/run_data_candidate_strict.py --market .`。脚本不联系外网，也不需要或保存正式私钥。返回非零表示存在失败或环境阻断；拿到 `E_UNSUPPORTED_ENV` 不要更改隔离策略。

- 单独的参数/故障测试：`PYTHONPATH=/path/to/omnicrawler/src python -m pytest -q tools/tests/test_data_candidate_integrity.py tools/tests/test_data_candidate_parameters.py`。18 个测试，覆盖 NaN/±Infinity 的拒绝、包含 205 条的分页及不覆盖/中止、TSV/命名空间边界、日期和字段别名、HTTP charset、不同阈值、来源 URL 等。这里的函数/适配器测试与 guest 的严格 worker 矩阵是不同层，不合并计算。

- 本次 guest 业务测试的市场源为 `07c4f8c2b139a379e832db592300cb339dd65a1d`。其后只校订 export-jsonl、url-canonicalizer、record-merge 候选的说明、注释或模块文档串；所有 11 个最终入口剔除模块文档串后的 Python AST 与已跑版本一致，草稿校验和宿主入口预检通过。未据此声称三份不同字节的最终清单已获相同签名。

## 发行和交接注意事项

- **人工审批**：`export-jsonl@1.2.0` 新申请 `records:read`、`artifacts:write`；正式出口和纯文本预览是不同操作。新权限须显式用于本版本，不能沿用空权限的授权结论。建议使用不同输出名，已有文件不覆盖。

- **记录合并**：`record-merge@1.1.0` 将跨行语义放在同一个响应的 processor 中，不再宣称单记录 transformer 可跨响应汇总；旧任务要迁移到 processor。复合键保留各分量边界；沿用历史的字符串去空白/小写行为，不据此承诺区分所有标量类型。`_sources` 是记录来源列表，不是所有字段的来源表。

- **论文下载**：合成边界验证了正向 DOI/level 的取值位置；实际严格 worker 验证仅覆盖缺 DOI 分支，未联网下载、未验证任何真实论文网站与 PDF 下载。

- **Feed**：WordPress 的 `published_gmt` / `modified_gmt` 有明确 UTC 语义；通用无偏移墙钟时间不冒充 UTC，JSON Feed/RSS 可省略无效项日期，Atom 的必填时间无有效来源时明确失败。

- **正式上架仍需维护者**：审阅候选、对最终字节复验、使用正式身份完成签名/权限复核，再更新目录和发布。不借用测试密钥、旧签名或测试回执。没有在本工作中发布、打包应用或推送远端。
