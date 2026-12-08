# PyPI 包元数据

## 一句话简介
使用 PyPI JSON API 采集包的版本、依赖、许可证、作者与发布历史。

## 功能说明
- 采集源：`https://pypi.org/pypi/<package>/json`，返回 `info` + `releases`
- 抽取字段：name、version、summary、requires_dist、license、author、releases
- 一次请求拿到全部版本，**不逐版本轮询**
- 匿名可用，无需 key

## 适用场景
- Python 依赖与许可证清点
- 包发布历史归档
- 与 npm-registry 模板配对做跨生态对比

## 占位符说明
| 占位符 | 必填 | 说明 |
|---|---|---|
| package_name | ✓ | 包名（PyPI 项目名） |

## 兼容性
- `min_core_version: >=0.15.0`
- `license: OmniCrawler-MIT`；API 行为依据 PyPI JSON API 文档；包元数据版权归各自作者

## 限制
只处理公开包。`releases` 可能很大，受 `http.max_response_bytes` 约束。
不下载 wheel/sdist 本体（本模板只做元数据）。
不判断包的安全性（那需要漏洞库，不在此模板边界内）。

## 使用方式
1. 在 GUI 模板市场安装（信任根验签通过）
2. 新建任务填写 package_name
3. 运行后 JSONL / CSV / XLSX 三种输出格式

### 固定样本
本候选的 sample 是合成的包元数据，不下载或执行任何包。
