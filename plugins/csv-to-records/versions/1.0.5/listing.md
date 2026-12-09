# CSV 转记录

> 兼容性：仅支持具备 `processor.record_batch` v1 能力的 OmniCrawler 源码。版本号相同但尚无此能力的宿主会在安装前拒绝。新协议仍需在任务中明确选择，不改变普通 CSV/TSV 处理流程。

把下载到的 CSV/TSV 内容变成结构化记录。

## 解决什么

CSV 看起来简单，真实文件里到处是坑：

| 坑 | 后果 |
|---|---|
| Excel 导出的 UTF-8 **BOM** | 第一个列名变成 `\ufeff名称`，永不匹配 |
| 字段里有**换行**（引号包着的正文）| 逐行 `split` 直接把表拆坏 |
| 分隔符是 `;` 或 Tab | 整行读成一列 |
| 行尾混用 CRLF/LF | 末列带 `\r` |
| 结尾空行 / 列数不符 | 静默丢数据 |

宿主导出侧已经处理了这些；这里是**导入侧**的对应实现。

## 判据（不猜）

1. 用标准库 `csv`（`QUOTE_MINIMAL` 语义），**不手写 split**；
2. 分隔符：显式给就用给的，否则**只在 `,` `;` `\t` 中嗅探**
   （候选刻意少，避免把正文里的竖线当分隔符）；
3. 列数不符的行**不丢弃**，标问题并放进 `problems`；
4. 空行跳过且**计数**，不静默。

## 操作

- `to_records` / `process`：返回 `records` / `fields` / `problems` / `skipped_blank` / `delimiter`。

## 限制

不做类型推断（数字/日期都以字符串返回）—— 那应该交给显式的字段类型声明。
不处理超过内存的超大文件（本插件是流式读入字符串，不是文件流）。

## 宿主契约 2

使用 processor 处理 CSV/TSV 响应正文。options 支持 delimiter、has_header、encoding。解析问题会作为 csv_diagnostic 记录返回。

未指定分隔符时按最多 20 条非空**逻辑记录**判断；引号中的换行、逗号不按物理行计数。歧义输入请指定 delimiter。

合法的引号内换行保留为单个字段。未闭合的引号会使记录边界不可判定：无论是否指定必需列，整份输入报错，不返回前半份数据或将下一条误拼进来。


## 可选：本地 CSV 批次（源码候选，未上架）

普通处理器仍输出每行记录。要在支持 record_batch v1 的宿主上按稳定的来源内键交付，必须选择本地文件、指定本插件以及数据集，并指明能够识别一行的列；仅安装插件或者仅设置 batch_key 都不会改变旧任务。

    source: {kind: file, local_files: [parts.csv]}
    extract:
      mode: csv-to-records
      processor_options: {batch_key: sku}
      plugin_batch: {version: 1, producer: csv-to-records, dataset: csv-rows}

不猜编号、不以行号补缺、不修改键的拼写。示例中两条完全相同的 SKU 行只由宿主接收一次；同键异值、缺少键、引号不闭合或行宽不齐会使这一批失败。批次模式要求无权限的严格验签处理器，保留宿主的行数、字节、来源和留证限制，不扩展到外部服务。
