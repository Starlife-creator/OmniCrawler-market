# Drupal JSON:API 节点
填写 `site_url` 和必需的 `content_type`（例如 `article` 或 `page`），请求 `/jsonapi/node/<content_type>` 并沿响应的 `links.next` 翻页。保留节点对象中实际提供的 id、attributes 和 relationships；不额外请求被关联的用户或资源。
与旧说明不同，`bundle` 不是模板参数。2.x 移除静默使用 article 的缺省行为：少填 content_type 时明确提示，不会无意请求 article。空 data 数组交付零条。
