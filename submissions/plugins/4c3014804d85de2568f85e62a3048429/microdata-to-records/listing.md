# microdata-to-records — schema.org microdata 转结构化记录

把页面里 `itemscope` / `itemprop` 标注的语义，直接解析成结构化记录。

## 为什么需要

电商、招聘、食谱、活动、软件下载站大量用 **microdata** 标注（搜索引擎靠它做富摘要）：

    <div itemscope itemtype="https://schema.org/Product">
      <span itemprop="name">Kindle Paperwhite</span>
      <meta itemprop="priceCurrency" content="CNY">
      <span itemprop="price">599.00</span>
      <a itemprop="url" href="/dp/B0ABCD">详情</a>
    </div>

这些 `itemprop` **就是站点自己声明的字段语义**。相比"第三个 td"或某个 class 名，
它们跨改版稳定得多 —— 站点换皮通常不会改微数据，因为那会掉搜索富摘要。

本工具的字段推断已经把 `itemprop` 当强信号，但那是**猜一个选择器**；
本插件补的是另一条路：**把整块微数据直接产出成记录**，不用写任何选择器。

## 取值怎么定（按规范，不是启发式）

| 标签 | 取哪个属性 |
|---|---|
| `meta` | `content` |
| `a` / `area` / `link` | `href` |
| `img` / `audio` / `video` / `source` / `track` / `embed` / `iframe` | `src` |
| `object` | `data` |
| `data` / `meter` | `value` |
| `time` | `datetime` |
| 其余 | 元素文本 |

属性缺失时退回文本（`meta` 除外 —— 它没有文本语义）。

## 输出形状

- **同名 `itemprop` 出现多次 ⇒ 列表**，只出现一次 ⇒ 标量。
  不把单值包成列表，免得每个字段都要 `[0]` 才能用。
- **嵌套 `itemscope` 收成子对象**（`offers` / `brand` / `aggregateRating`），
  不平铺 —— 平铺会让 `offers.price` 与商品自己的 `price` 撞名。
- 每个实体保留 `_type`（完整的 `itemtype`），也写进 `record_type`。

示例输出（上面那段 HTML）：

    {"_type": "https://schema.org/Product",
     "name": "Kindle Paperwhite",
     "priceCurrency": "CNY",
     "price": "599.00",
     "url": "/dp/B0ABCD",
     "offers": {"_type": "https://schema.org/Offer", "price": "559.00", ...}}

## 参数

| 键 | 默认 | 说明 |
|---|---|---|
| `item_type` / `types` | 不过滤 | 只保留 `itemtype` 含该子串的实体（如 `Product`、`JobPosting`）|

## 判据（不猜）

1. **只认显式标注**：不在任何 `itemscope` 内的 `itemprop` 按规范忽略，并记一条可读问题；
2. **不改写取值**：不去空格内的数字格式、不做单位换算、不猜语言；
3. **没有微数据不是错误**：返回空数组 + `problems: ["这一页没有任何 itemscope 标注（不是解析失败）"]`，
   让调用方分清"这页本来就没有结构化数据"与"配置写错了"；
4. 解析器对不规范 HTML 容错（栈式闭合），**不静默吞异常** —— 真解析不动会给出原因。

## 适用与不适用

✅ 结构化标注完整的电商详情页、招聘列表、菜谱、活动页、软件目录；
❌ 只有 **JSON-LD** 的站点（用 `jsonld` 来源）、只有 **RDFa** 的站点（本插件不解析 `typeof`/`property`）。

## 关于扫描器提示的 `base64` 调用（审核需知）

`scan_plugin.py` 会对 `base64.b64decode` 报一条**人工复核警告**（不是失败）。
本插件里它的用途只有一处、边界明确：

- **输入**：宿主经 `processor.process` 载荷传来的 `body_b64`（响应正文的 base64，
  这是契约规定的载体，见 `docs/PLUGIN_CONTRACT.md`）；
- **输出**：UTF-8 文本交给 `html.parser`；
- **不做的事**：不解码后执行、不写文件、不发网络、不解析成代码对象；
  `errors="replace"` 保证任意字节序列都不会抛。

与仓内既有插件（`chronicle-capsule` 等）对同一字段的处理方式一致。

## 许可

MIT。

processor.process / parser.process 的 options.item_type（或 types）支持完整类型 URI 或完整短名，可传字符串/数组。不以子串匹配，例如 Product 不匹配 ProductGroup。

## 1.0.2

只提取实际内容中的 microdata。template、script、style、noscript 内的整个子树（包括嵌套模板、属性值与 itemscope）不会新增记录或污染外层实体。
