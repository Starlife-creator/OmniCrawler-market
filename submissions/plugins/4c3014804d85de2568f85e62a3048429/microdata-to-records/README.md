# microdata-to-records

把页面里 **schema.org microdata**（`itemscope` / `itemprop`）标注的语义，
直接解析成结构化记录。

## 这是什么

电商、招聘、菜谱、活动、软件目录站大量使用微数据 —— 那是给搜索引擎做富摘要的标准，
**站点改版通常不会动它**（动了会掉富摘要）。所以它比 class 名 / "第三个 td" 稳定得多。

本插件的字段推断**不去猜选择器**，而是直接把整块微数据读成记录：

    <div itemscope itemtype="https://schema.org/Product">
      <span itemprop="name">Kindle</span>
      <span itemprop="price">599.00</span>
    </div>

    ↓

    {"_type": "https://schema.org/Product", "name": "Kindle", "price": "599.00"}

## 取值规则（按 microdata 规范，不是启发式）

| 标签 | 取哪个属性 |
|---|---|
| `meta` | `content` |
| `a` / `area` / `link` | `href` |
| `img` / `audio` / `video` / `source` / `track` / `embed` / `iframe` | `src` |
| `object` | `data` |
| `data` / `meter` | `value` |
| `time` | `datetime` |
| 其余 | 元素文本 |

同名 `itemprop` 出现多次 ⇒ 列表；只出现一次 ⇒ 标量。
嵌套 `itemscope`（如 `offers`、`brand`、`aggregateRating`）收成**子对象**，不平铺。

## 用法

```yaml
# 任务配置里作为 processor 使用
extract:
  mode: json      # 换成插件名，或经 processor 挂载
```

也可直接调用：

```python
import microdata_to_records as m
items, problems = m.extract(html_text)
```

## 参数

| 键 | 默认 | 说明 |
|---|---|---|
| `item_type` / `types` | 不过滤 | 只保留 `itemtype` 含该子串的实体（`Product`、`JobPosting`…）|

## 边界

- 只认 **microdata**；**JSON-LD** 请用 `jsonld` 来源，**RDFa**（`typeof`/`property`）本插件不解析；
- 没有微数据的页面返回空数组 + 可读 `problems`，**不当作错误**；
- 不修改取值（不去数字格式、不做单位换算、不猜语言）。

## 测试

```bash
python -m pytest tests/ -q
```

12 条用例，覆盖规范取值来源、单值/多值、嵌套实体、过滤、畸形 HTML、
以及两条**装配层**守卫（宿主发的是 `processor.process`；正文在 `result.body_b64`）。

## 许可

MIT。
