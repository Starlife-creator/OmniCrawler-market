# npm 包元数据

## 一句话简介
使用 npm Registry 公开 API 采集包的版本、依赖、许可证、维护者与发布时间。

## 功能说明
- 采集源：`https://registry.npmjs.org/<package>` 返回完整 packument
- 抽取字段：name、dist-tags、versions、dependencies、license、maintainers、time
- 一次请求拿到整包元数据，**不逐版本轮询**（那是 N 倍请求换同样的信息）
- 匿名可用，无需 key

## 适用场景
- 依赖树与许可证合规排查
- 包版本发布节奏跟踪
- 维护者变更监控

## 占位符说明
| 占位符 | 必填 | 说明 |
|---|---|---|
| package_name | ✓ | 包名，可含 scope（如 `@types/node`） |

## 兼容性
- `min_core_version: >=0.15.0`
- `license: OmniCrawler-MIT`；API 行为依据 npm Registry 文档；包元数据版权归各自作者

## 限制
只处理公开包；私有 registry 需自行改 `source.seeds` 与凭据。
超大的 packument（数万版本）受 `http.max_response_bytes` 约束。
不解包 .tgz（本模板只做元数据）。

## 使用方式
1. 在 GUI 模板市场安装（信任根验签通过）
2. 新建任务填写 package_name
3. 运行后 JSONL / CSV / XLSX 三种输出格式

### 固定样本
本候选的 sample 是合成的包元数据，不下载或执行任何包。
