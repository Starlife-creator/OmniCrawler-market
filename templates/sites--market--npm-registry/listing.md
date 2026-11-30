# npm 包元数据

使用 npm Registry 公开 API 采集包信息。

## 数据源

`https://registry.npmjs.org/<package>` 返回完整 packument（含所有版本的 dependencies / license / maintainers / time）。

## 判据

- 只读公开 Registry，匿名可用；
- 一次请求拿到整包元数据，**不逐版本轮询**（那是 N 倍请求换同样的信息）；
- 不解包 .tgz（本模板只做元数据）。

## 限制

只处理公开包；私有 registry 需自行改 `source.seeds` 与凭据。
超大的 packument（数万版本）受 `http.max_response_bytes` 约束。
