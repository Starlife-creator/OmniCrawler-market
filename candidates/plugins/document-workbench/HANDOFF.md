# document-workbench 1.0.2：未签名候选，不是市场发布

基线为市场 `1ec0953016dd83193de09cfd0b4d5071771603ca` 的 `plugins/document-workbench/`，现行 `1.0.0`；其 `package.manifest.json` SHA-256 为 `499df32ae50d8bddd1d729053b6bd71022117466cd3b2c87649f1c1b4c1ef979`。宿主基线 `5da9a17a7cb5a62481d6a0085ff0cca0cbf2ddb4`。这个目录下的 `1.0.2/` 是可供审阅的完整运行源码，以现行签名清单的文件内容为起点；旧源码、旧发布包、旧签名、在线目录均未改。版本号是建议值；若维护者另有页归属候选，须先合并审阅，不得覆盖其分支。

- 借用的 PDF 项目配置不再因文件名以 `tmp` 开头被删除。内联配置只清理本次用标准库上下文创建的临时文件；入口适用原有静态策略，无豁免。
- 插件可选接受**实际已验签、已启用且项目授权**的 `component:ocr` 原生协议；数据包、Python Wheel-Pack、原生运行时分开报告。市场中安装的 wheels 不是可执行 `.ocp`；系统 Tesseract 可以显式使用已验签中文词库，不产生全局解释器授权。新桥接需要配套宿主；老宿主不提供这一能力。
- `pdf` 默认不把工作台结果插入主爬取记录流。SQLite/五表结果不是主流记录数，不能把 `main_records=0` 宣布为成功采集；如需主流输出应另做显式选项，规定来源、页码、run_id、字段映射及去重，再用真实输出验收。
- 回归在 `candidates/tests/test_document_workbench_candidate.py`，需要配套宿主置于 `PYTHONPATH`、PyMuPDF 与系统 Tesseract 英文数据。中文场景额外设置 `PDF_TEST_COMPONENT_CAS`（已核验构件缓存）、`PDF_TEST_OFFICIAL_PUBLIC_KEY`（官方**公钥**）、`PDF_TEST_CJK_FONT`（NotoSansCJK-Bold.ttc）。用临时生成的测试创作者、维护者密钥安装候选，执行正常严格入口；这并不等于官方签名或上架。固定合成样本的 OCR 通过不代表任意字体、排版都可准确识别。
- 正式签名、更新 catalog/归档、分平台发布需要维护者后续操作；不要把测试签名、文件缓存或私钥带入交付。无模型的 Paddle/EasyOCR/docTR 不算通过；原生执行须有匹配的签名 `.ocp`、模型以及对应项目许可。

后续补完：候选增加 `extraction.record_grouping` 显式页组，完整配置、限制与不覆盖旧导出的语义见候选 README。组合回归 `candidates/tests/test_document_workbench_page_groups.py` 通过真实严格 CLI 回读 SQLite、CSV、XLSX；固定封面与续页不会被默认为新单据。默认仍无自动文档切分。主流记录导入由配套宿主的独立显式选项决定，本候选本身不篡改爬虫主流计数。
