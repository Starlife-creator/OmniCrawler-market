# HTML 转纯文本

给下游（全文检索 / 摘要 / 人工复核）一个可读的文本列。

## 解决什么

抽出来的正文常带整段 HTML。下游要做检索或过 LLM 时，标签、脚本、样式全是噪声；
而直接用正则去标签会把 `a<b` 这类**文字内容**也吃掉。

## 做法

用标准库 `html.parser` 做词法级遍历，**不用正则**：

- 丢弃 `script` / `style` / `noscript` / `template` / `svg` 的**内容**；
- 块级标签（p / div / li / br / tr / h1-h6 / blockquote / pre / table）转换行；
- `html.unescape` 解码实体（`&amp;` → `&`）；
- 压缩连续空白，但保留段落分隔。

## 判据

1. **不猜语义**：不做智能摘要，只做确定性文本化；
2. **不丢文字**：任何非 script/style 的文本节点都保留；
3. **幂等**：对纯文本再跑一次结果不变。

## 操作

- `process`：批量给记录加 `text` 列；
- `to_text`：单段 HTML 转换。

## 限制

不做 CSS 隐藏元素判断（`display:none` 的文字仍会保留）—— 那需要 CSS 引擎，超出「纯标准库」的边界。
表格会被展平成行文本，不做列对齐。

## 宿主契约 2

使用 processor 转换 HTML 响应正文，或用 transformer 转换记录中的 HTML 字段。options 支持 target_field、max_chars，processor 支持 encoding，transformer 支持 field。

正文解码依序使用显式 encoding、HTTP Content-Type 的 charset、UTF-8。声明未知或字节无效会明确失败，不以替代字符污染正文。
