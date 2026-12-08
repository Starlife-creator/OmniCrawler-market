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
- **畸形输入不抛栈**：`channel` 不是对象、`records` 不是数组、
  或者列表里混了 `null`/数字/字符串，都会返回带说明的 `problems`，
  而不是抛 `AttributeError`。

  ★ 这条是**实测补的**：插件跑在隔离子进程里，异常栈经宿主转述只剩
  「插件执行失败」，作者拿不到 `'str' object has no attribute 'get'`
  这种线索。第一版没做这层归一化，探针一测就崩在两个 payload 上。
  被跳过的非对象记录会**计入 problems**（`跳过 N 条非对象记录`），
  不静默丢弃。

## 输出

`content`（feed 全文）+ `problems`（缺哪些字段）。

正式路径接受 link/url、published/published_at、updated/modified_at；JSON Feed 保留 content_text/content_html。条目时间必须带 UTC 偏移；已知上游使用无偏移 UTC 时间时可显式 options.assume_utc=true。无效或不含时区的可选时间省略，warnings 指出记录及字段；Atom 缺有效更新时间则拒绝产物。生成时间只用于 Feed 头，绝不补成条目发布时间。
WordPress 提供的明确 UTC 字段 published_gmt / modified_gmt 优先于无时区的本地 published_at / modified_at。
