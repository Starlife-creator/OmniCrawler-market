# URL 规范化

把「同一个页面的多种写法」收敛成一个去重键。

## 解决什么

同一篇内容在站内常有多种 URL 形态：

| 写法 A | 写法 B | 是不是同一页 |
|---|---|---|
| `/post/1` | `/post/1#comments` | 是 |
| `/post/1` | `/post/1/?utm_source=wx` | 是 |
| `/post/1` | `/post/1/?b=2&a=1` | 是（参数顺序不同）|
| `/post/1` | `/post/1?page=2` | **不是** |

不去重的话，增量抓取会把同一页当成多条记录，**变更通知也跟着变吵**。

## 判据（刻意保守）

1. 只做**确定性归一**：小写 scheme/host、去默认端口、去 fragment、排序 query、去跟踪参数；
2. **不删有语义的参数**（`page` / `id` / `q`）—— 删了会把不同页面合并成一条；
3. **不解析相对路径**：没有 base 就原样返回并标 `relative: true`；
4. **不跟随重定向**：本插件无网络能力。

## 操作

- `process`：批量给记录补 `_url_key`，并标出 `_url_duplicate_of`；
- `canonicalize`：单条 URL 归一。

## 限制

只对 `utm_` 家族作前缀匹配；`gclid`、`fbclid` 等已知营销键精确匹配。不会因为 `ref_id` 或 `fbclid_suffix` 看起来相似就将它们删除。需要保留营销参数时请设置 `drop_tracking: false`。
不处理 IDN（国际化域名）的 punycode 互转。

## 宿主契约 2

使用 transformer 处理已提取的记录。options 支持 field、drop_tracking、sort_query 和 keep_fragment。

默认保留业务键（如 ref_id）及输入字段，只写 _url_key；URL 含身份信息时输入字段也保持脱敏。replace_source=true 才将普通输入字段替换为规范串。仅明确的营销键或 utm_ 参数族会移除，保留 IPv6 authority 的方括号。
缺少默认 url 字段时，宿主单记录 transformer 可用该记录的 source_url 只生成 _url_key，不新造空 url 字段；显式字段缺失则原样保留。

**1.0.3 修正**：字段值为**纯空白串**（如 `"   "`）此前被当作有来源，会写出一个空的 `_url_key` 列（伪空）。现与缺失 / None / 空串一致判为「无来源」：先 strip 再判真值，无 source_url 时不写 `_url_key`，有 source_url 时改用 source_url 生成。
