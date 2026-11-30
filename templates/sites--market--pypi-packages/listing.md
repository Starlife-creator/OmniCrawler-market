# PyPI 包元数据

使用 PyPI 官方 JSON API 采集包信息。

## 数据源

`https://pypi.org/pypi/<package>/json` 返回 `info`（元数据）+ `releases`（每个版本的产物清单）。

## 判据

- 只读公开 API，匿名可用；
- 一次请求拿到全部版本，**不逐版本轮询**；
- 不下载 wheel/sdist 本体（本模板只做元数据）。

## 限制

只处理公开包。`releases` 可能很大，受 `http.max_response_bytes` 约束。
不判断包的安全性（那需要漏洞库，不在此模板边界内）。
