# field-alias · 1.1.1

既有非空规范列优先；不同的源值（即使只有一个）保存在冲突证据中，再按 drop_source 合并。

源码候选，尚未签名或进入当前市场。基线：field-alias@1.1.0。

# field-alias · 字段别名归一

把不同站点/语言的**同义列名**统一成一套，用于跨站合并。

## 解决的问题

同一次跨站采集里，「商品名」可能叫 `标题`、`名称`、`title`、`product_name`。
合并多来源时下游拿到的是**四列**，每列都只有一部分行有值 —— 得再写一遍清洗脚本。

给一张别名表即可：

```yaml
transformers:
  - name: field-alias
    options:
      aliases:
        商品名: [标题, 名称, title, product_name]
        价格:   [价格, price, 售价]
```

## 三条判据（刻意保守）

| 判据 | 为什么 |
|---|---|
| **只合并同一目标名下的别名** | 「卡片标题」和「正文」是两回事；模糊匹配猜错比不做更糟 |
| **冲突如实回报，不静默取舍** | 同一行两个别名都有不同值时，保留第一个非空并写进 `conflicts` |
| **原列默认不删** | 用户要能回查原始数据；`drop_source: true` 才删 |

空白（`None` / 空串 / 纯空白 / 空列表）不算「有值」——
否则一个空列会把有值的同义列压掉。

## 宿主逐条转换

把 `field-alias` 放在上方的 `transformers` 列表中，不要设置为 `processor`。
OmniCrawler 对每条记录调用一次 `transformer.transform`。例如 `record.data` 为
`{"标题": "A", "价格": 0}`，配置 `aliases: {商品名: [标题]}` 后，数据为
`{"标题": "A", "商品名": "A", "价格": 0}`。非空的规范列优先；数字 0 和布尔值 false 都不算空。
如需删去成功映射的源列，在同一 `options` 内设置 YAML 布尔值 `drop_source: true`。

当一行有两个取值不同的别名时，在该行的 `record.evidence._field_alias_conflicts`
中查看各列原值。不改写已有证据：如果这个键已有不同的内容，新证据使用带数字后缀
的键（`_field_alias_conflicts_2` 等）。记录的来源地址和类型保持不变。

## 旧版批量入口的输出

直接调用 `processor.alias` 时，传入 `{"items": [...], "config": {"aliases": {...}}}`，
仍返回下列批量报告。它不是宿主的 `processor.process`，宿主不会自动调用这个旧入口。

```json
{
  "items": [...],
  "renamed": {"商品名": ["title", "名称", "标题"]},
  "conflicts": [{"index": 0, "field": "商品名", "values": {"标题": "A", "名称": "B"}}],
  "dropped": [],
  "summary": {"targets": 2, "merged": {...}, "conflict_count": 1, "dropped": []},
  "summary_text": "别名归一完成：合并 2 个目标列；1 处取值冲突已如实回报（保留每行第一个非空值）"
}
```

## 权限与数据去向

**零权限**（`permissions: []`）。运行于隔离子进程，**不能 import omnicrawler**，
不读文件、不联网、无第三方依赖 —— 纯函数，输入来自 payload，输出是纯数据结构。

## 兼容性

- OmniCrawler `>=0.12.0`（含契约 2 的逐条转换适配器）
- 许可：MIT
- 执行模式：`subprocess`（沙箱）

## 已知限制

- 不做模糊/相似度匹配（见上表第一条）。列名差异很大的请显式写进别名表。
- 别名只匹配记录顶层列名，不解析点分的嵌套路径。避免在一张别名表里把同一个名字同时用作目标名和另一个目标的别名。
