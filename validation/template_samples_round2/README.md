# 第二轮模板样本：22 个补充包

基于主仓 `6a7b897c250cb12591d5ab3778d3e09e0f6d9b5a`、市场仓 `fd2e96dba0a330cab052a5f4136084e590959116` 的官方模板。每个 ID 的 `sample/` 对应生产包内的同名目录；输入和真值是合成数据，描述里的站点 URL 只是来源形状，不会发出请求。GTFS Static 附有实际二进制 ZIP；其真值断言描述附件，不是业务数据行。

这些文件保存在验证目录，未修改已签名的官方模板、目录、历史版本或签名文件，不能直接覆盖安装目录。要在正式市场分发，使用新版本、把样本纳入整包清单，再走正式双签和 catalog 发布。不要手工往旧的签名包补文件。

## 运行

用现有主仓源码和依赖，在市场仓根目录运行，下方路径按实际检出位置替换：

```sh
HOST=/path/to/OmniCrawler
D=validation/template_samples_round2
export PYTHONPATH="$HOST/src"
export PYTHONDONTWRITEBYTECODE=1
export OMNI_TEMPLATE_TRUST_KEY="$HOST/configs/plugin_trust.pub.pem"
python "$D/verify_samples.py" \
  --market . --trusted-key "$HOST/configs/plugin_trust.pub.pem" \
  --report /tmp/omnicrawler-template-matrix.json --allow-specialized-route
python -m pytest -q -p no:cacheprovider "$D/test_candidate_packaging.py"
```

第一个命令实际逐个验签安装官方包；旧签名样本走正式预览，新样本在官方模板逻辑上做**未签 overlay** 预览。四种非内置路线仍在报告里显示 `needs_specialized_route`；允许此命令完成不等于这四项已经通过。第二个命令仅用临时测试身份制作新的递增版本，真实安装 22 份，回读样本字节并逐一证明修改一个字节即拒绝；不使用正式私钥。

## 专用路线

在支持默认严格插件 worker 的 Linux 验收环境中运行：

```sh
OMNICRAWLER_TEST_MARKET="$PWD" PYTHONPATH="$HOST/src" \
  python -m pytest -q -p no:cacheprovider "$D/test_specialized.py"
```

- Open-Meteo：正式签名 `hourly-weather-rows` 插件和回环响应，回读 SQLite、JSONL。
- arXiv：原生 OAI-PMH XML 处理和回环响应，回读 SQLite、JSONL。
- GeoJSON：在内置预览以外，另跑真实本地文件任务；不接触外部来源。
- GTFS Static：在回环下载附件，回读原 ZIP、SHA-256 和 stops.txt；没有业务记录是正确行为。
- GTFS Stops：正式签名 `csv-to-records`，导入本地 stops.txt，回读两站业务字段。
- 社交模板的固定预览核实的是 DOM 提取结果，不是实际站点、登录或所有浏览器的执行结果。

不要关掉隔离来制造测试通过。环境不支持默认插件隔离时，单列为环境阻塞。

发布后使用同一个 `verify_samples.py` 对正式目录复验。旧宿主不支持的条目单列 `incompatible`；如只做现状盘点，可显式传 `--allow-incompatible`，不能把它解释为安装通过。临时双签演练固定在原始签名目录序号 1791080387；发布后重跑该历史实验时，用 `OMNI_TEMPLATE_MARKET_BASELINE` 指向存档的签名快照。


### GTFS Static 1.1.1 的离线 ZIP 样本

未签名候选目录只存源码、样本描述和期望值，不存放 ZIP。离线验收请读取本目录下
`transport/market/gtfs-static/sample/feed.zip`，对照候选的 `sample/expected.json`：
归档 1,091 字节，SHA-256 为 `a30756b0e7ae438b3529cc079d82da8a25f9088eb4aaaa6c115b6fc5a2418916`。
正式签名包 `templates/transport--market--gtfs-static/versions/1.1.1/sample/feed.zip` 保留相同字节。
验收同时核对两份归档、内部 `stops.txt` 的长度与摘要；无需网络。
