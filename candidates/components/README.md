# 组件修订候选（未签发）

这些是供维护者审阅的下一版本源码，**不是可安装的市场条目**。没有拷贝签名、改公开目录或改旧包。每个目录含候选 recipe.json、listing.md、deps.lock.json。构件 URL、大小、SHA-256、平台选择、入口均保持原样；依赖闭包清单沿用原配方，绑定摘要按候选配方重新计算。能力名变化仅限版本跃迁的 MinHash 条目。

| ID | 原版本 → 候选版本 | 正式源位置 |
|---|---|---|
| `convert-markdown` | 1.0.0 → 1.0.1 | `components/convert/convert-markdown` |
| `dedup-simhash` | 1.0.0 → 2.0.0 | `components/extract/dedup-simhash` |
| `deepdiff` | 1.0.0 → 1.0.1 | `components/diff/deepdiff` |
| `export-xlsx-stream` | 1.0.0 → 1.0.1 | `components/export/export-xlsx-stream` |
| `extract-article` | 1.0.0 → 1.0.1 | `components/extract/extract-article` |
| `extract-table` | 1.0.0 → 1.0.1 | `components/extract/extract-table` |
| `fix-text-encoding` | 1.0.0 → 1.0.1 | `components/convert/fix-text-encoding` |
| `humanize` | 1.0.0 → 1.0.1 | `components/convert/humanize` |
| `isodate` | 1.0.0 → 1.0.1 | `components/extract/isodate` |
| `markdownify` | 1.0.0 → 1.0.1 | `components/convert/markdownify` |
| `ocr-doctr` | 1.0.2 → 1.0.3 | `components/ocr/ocr-doctr` |
| `ocr-easyocr` | 1.0.2 → 1.0.3 | `components/ocr/ocr-easyocr` |
| `ocr-paddle` | 1.0.0 → 1.0.1 | `components/ocr/ocr-paddle` |
| `ocr-rapidocr` | 1.0.2 → 1.0.3 | `components/ocr/ocr-rapidocr` |
| `parse-datetime` | 1.0.0 → 1.0.1 | `components/extract/parse-datetime` |
| `parse-feed` | 1.0.0 → 1.0.1 | `components/extract/parse-feed` |
| `pypdf` | 1.0.0 → 1.0.1 | `components/extract/pypdf` |

维护者如决定采用，先复核候选语义样本和现有签名基线的差异；按项目既有流程保留旧版本，再独立审批新的包签名和目录更新。要回读下载的目录与包、在目标平台验收，之后才能标注正式可用。不可把这些目录直接当作签名版本使用。tesseract-chi-sim 仍是 1.0.1 语言数据，已修的能力声明没有再改。

验证边界：`tools/tests/test_component_candidate_sources.py` 只校验候选与已发布来源的关系，不运行不可信候选代码。业务样例另见 `tools/component_examples.py`，在只预装对应已验证依赖的独立测试环境中运行指定案例，不下载依赖、启动插件或代替宿主正式验收。JSON Feed 走主程序现有 JSON 提取器（宿主回归），不是把输入喂给不支持该格式的 feedparser。
