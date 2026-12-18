# 第七场景数据草稿：图书馆临时开放时段清册

尚未签名、验签、安装、运行、登记或发布。拟用新 ID civic/market/library-hours-feature-register@1.0.0，不复用市场本地 GeoJSON 1.0.1 的包或签名/创作者，也不覆盖此前不同 ID 的较宽 JSON 方案。仅用户自有合成数据，不涉及真实地理坐标或营业。此处只留一个已有宿主原生路径；不发明增强依赖或假验收。在 f75 scenario_preview.py:107–119 路线长度允许 1–8，schema 确有单路合法位。不会提前增加 #83、#93 或 K57 完成数。

- template.yaml 以宿主原有 file/local_root/local_files → JSONProcessor 的 $.features[*] → 逐条 properties → 默认 JSONL；类型声明均在现有范围内，固定精确业务键 branch_id+service_date。GeoJSON 的 geometry 故意为 null，既不泄露坐标，也不暗示已做地理处理。未增加 Egress 模式/越权配置；现有 runtime 的实际隔离将来另证。
- scenario.v1.json 只声明精确一条 native-local-json，plugins/components 空数组，字段与 template 同步，卡状态 unverified。路线预览只验目录、包及声明，不执行、不能替代该输入产生真实结果的验证。相对于六题，本场景是分馆与日期的离线清册，而不是一般新闻/企业目录。
- library-hours.fixture.geojson 是一个人工构造独立原件，含三项有据属性。同一分馆两日、另一分馆同日分开；预期实际运算得到下面三条、类型完全一致（不是三个来源或签名证据）：

```json
[
  {
    "branch_id": "SYN-LIB-01",
    "service_date": "2030-01-12",
    "hours_label": "10:00-17:00",
    "is_closed": false,
    "revision": 0
  },
  {
    "branch_id": "SYN-LIB-01",
    "service_date": "2030-01-13",
    "hours_label": "closed",
    "is_closed": true,
    "revision": 1
  },
  {
    "branch_id": "SYN-LIB-02",
    "service_date": "2030-01-13",
    "hours_label": "08:30-21:00",
    "is_closed": false,
    "revision": 2
  }
]
```

未来独立检验只选这份已授权文件，使用已有宿主在独立普通源码工作区做真实模板参数→计划→只读试跑→正式 JSONL/SQLite 对照，保证两个分馆三复合键、revision 的 0 和 is_closed 的 false 均不误变，任何无源日期不能补。先选 Linux 普通源码支持的受控路径亦可，不把它冒称正式 GUI 屏显验收；不尝试打开旧 K57 CSV/TSV 或另一 Windows 会话。当前未运行产品。正式市场卡还必须是同一个经过另行批准的真实目录行 + 正式创作者/维护者双签包，manifest 收 exact 场景/模板；GUI 固定样本按受控 staging 将同一 GeoJSON 原件字节加入 stock sample/body.txt 并另写 fixture.json/expected.json 后验签，目录预览不等真实试跑。在此之前，单路数据源审可以完全独立推进，不一定要求现在签名，不能拿私有 unsigned 测试增加整卡或原项数。

## 已确认的正式市场 GUI 缺口

即使将来同一包可以走正式 CLI scenario-preview，不能宣布 GUI 卡自动出现。当前 f75 src/omnicrawler/gui/views/template_market.py:501 的 describe_card 读的是目录行，不打开包内 scenario.v1；de21 tools/catalog_lib/common.py:127 的目录模板白名单没有 scenario_card，schema.py:430–438 会拒手加的未知字段。需要另经批准完成正式目录构建/消费接线（只发经过整包验证、与同一 scenario.v1 内容精确一致的声明），不能手写签名目录或伪造市场字段。若未来要证明真实 GUI 固定样本，按钮要求 templates_installed 中用户另行授权的同一已签新版，须在私有项目按正式入口安装、并真实点按钮；本轮未授权、没有安装。没有这两个 GUI 门时，只能分别注明私有源码稿、正式 CLI 声明（将来获准时）或独立执行证据，不能相互替代。

本稿选择的是普通 template 渲染后由用户单独授权的明确本地任务，而不是受限的已验模板快捷启动。f75 services/verified_template_launch.py:34–41,65–79 的 _FILE_SCOPE 只接收 source.kind/local_files、规定的输出键等；本稿显式 local_root、incremental、outputs.exporter 和隔离配置超出，即使以后签名也不能用 run-local-verified 通过。不得为充通过临时删护栏，也不能把签名、场景预览或普通本地试跑说成正式快捷入口。各路径需要保持分开。