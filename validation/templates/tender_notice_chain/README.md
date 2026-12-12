# A2：TED / eForms 公告修订的本地证据样例（未签发）

用于核对同一采购程序中的同一标段，投标截止或开标时间究竟改了什么。这里没有接入 TED、抓取公告、签名上架或改写工作区数据。`baseline.xml` 和 `change.xml` 是按 UBL 2.3/eForms 真实命名空间构造的**合成节选**，不是线上原件，也不是通过完整 XSD 校验的公告。

## 从市场仓根目录运行

使用带有 `defusedxml`、`pytest` 和配套主仓源码的 Python 环境。以下为 PowerShell 7 示例，最后一条命令只预览，不发布。

```powershell
$env:PYTHONPATH = (Resolve-Path '..\OmniCrawler\src').Path
$d = 'validation\templates\tender_notice_chain'
python -m pytest -q $d
python "$d\eforms.py" "$d\baseline.xml" "$d\change.xml"
python "$d\eforms.py" --bundle-only "$d\baseline.xml" "$d\change.xml" | Set-Content -Encoding ascii "$env:TEMP\ted-preview.json"
python -m omnicrawler delivery revision-preview "$env:TEMP\ted-preview.json" --materials "$d\materials.json"
```

样例故意颠倒两个标段的顺序。预期只改变 `LOT-0002` 的 `deadline`：2026-07-03 14:00 → 07-06 14:00（均 +02:00）。开标仍为 07-08 15:30；询问截止没有混入。材料清单指向同目录的两份 XML，主仓核验的是文件字节与摘要一致，**不是**确认来源身份或认定法律效力。

## 如何判断

- `adapt([(来源引用, XML原始字节), ...])` 输入明确基线及顺序紧邻的后继。限定 UBL ContractNotice、同一 `ContractFolderID`，按 `(程序, LOT-xxxx)` 而不是位置合并。BT-758 仅支持明确指向前一份 `UUID-两位版本` 的 notice-id-ref；不猜测发布号别名、前驱、分支或日期排序。重复标段、重复时间节点、多重/缺失前驱等歧义拒绝整组。
- 默认 JSON 的 `observations` 保存原字节 SHA-256、标识、前序与变更范围、各字段原文和定位 XPath；前缀表见脚本 `NS`，两个时间节点的联合定位使用 XPath 的 `|`。只读各标段的 TenderSubmissionDeadlinePeriod 和 OpenTenderEvent，忽略其他日期。
- `bundle` 是宿主的只读预览输入。后续仅对 ChangedSectionIdentifier 明列的标段、前后均有明确时间且实际时刻变化的字段提出补丁。变更标段不代表每个字段都具有法律授权；不分析自由文本。相同时刻不同偏移不生成补丁，但保留两版原文。
- `skipped` 必须与预览一起审阅。缺时间、时刻未声明偏移、偏移为 `-00:00`、未明列的标段差异或缺失旧标段等不能当作删除、清空或有效新值；旧值只是上一次有证据的观察。没有开标字段时不臆造开标。只输出 `--bundle-only` 时，待核项另写 stderr，不能单用宿主状态判定完整。
- 禁止 DTD，单份 XML 上限 8 MiB，每组最多 512 份、128 MiB；宿主 CLI 接收最多 2 MiB 的预览 JSON。真实外部材料须另存原始字节，另配版本到相对路径的材料清单。样例不是通用解析器、安装模板或公告发布器。

字段依据：[TED eForms Schema Usage §7、§8、§11](https://docs.ted.europa.eu/eforms/latest/schema/all-in-one.html)；[OP-TED SDK 示例的命名空间](https://github.com/OP-TED/eForms-SDK/blob/develop/examples/notices/cn_24_minimal.xml)。
