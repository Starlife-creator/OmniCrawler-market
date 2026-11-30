# Feed 构建

把采集结果转成合规的 RSS 2.0 / Atom / JSON Feed。

## 解决什么问题

把抓取结果交回给用户的阅读器，比自己做个页面更省事 —— 阅读器已经解决了
"标为已读、按分类、搜索"。但三种 feed 格式的**必填项各不相同**，
漏一个字段阅读器就整份拒收，且各家报错信息极不友好。

## 三种格式的必填项

| 格式 | 必填 |
|---|---|
| RSS 2.0 | channel 与 item 各一套 `title` / `link` / `description` |
| Atom | `id` / `title` / `updated`，**每条 entry 也要 id** |
| JSON Feed 1.1 | `version` / `title` / `items[].id` |

## 判据与边界

- **缺必填项明确报错并指出缺哪个**，不静默补空串 —— 补空串会让 feed
  校验通过但内容坏掉。
- **Atom 缺 id 是最常见的"阅读器不显示"原因**，这里单独给提示文案。
- 时间格式按各自 RFC：Atom 与 JSON Feed 用 RFC 3339，RSS 用 RFC 822。
- **HTML 必须转义**（`&` / `<` / `>`）—— 一个含 `<` 的标题就能毁掉整个 feed。
- 只生成内容，**不发送**（投递是宿主的事）。

## 输出

`content`（feed 全文）+ `problems`（缺哪些字段）。
