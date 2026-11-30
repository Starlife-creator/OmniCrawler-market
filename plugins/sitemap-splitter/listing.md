# Sitemap 拆分

把 sitemap 索引展开成可直接喂给抓取的 URL 清单。

## 解决什么问题

真实站点很少只给一个 sitemap：

    /sitemap.xml            ← 索引，列出 N 个子 sitemap
    /sitemap-posts-1.xml    ← 每份几万条
    /news-sitemap.xml       ← 另一种类型

自己写解析要处理三件麻烦事：**索引递归**、**相对 URL**、**优先级过滤**。

## 判据与边界

- **不做网络请求**。接收已抓到的 sitemap 文本，只解析 —— 抓取由宿主经
  `EgressBroker` 完成，插件看不到也不能发起出网。
- **索引递归有上限**（`max_depth` 默认 3），防循环索引吃满内存。
- **相对 loc 按所在 sitemap 的 base 解析**；解析不了标注 `invalid`，**不猜**。
- **`priority` 缺失不默认成 0.5**。缺失就当缺失，过滤时**一律保留** ——
  否则过滤会把整站砍掉一半而用户不知道为什么。输出里单列
  `kept_missing_priority` 让你看见有多少条是"因为没有优先级才留下"的。
- 支持 `lastmod` 过滤（`since`），按 ISO 8601 自带偏移比较。

## 输出

`urls`（页面清单）、`child_sitemaps`（子索引）、`kind`、
以及各项 `dropped_by_*` 计数。
