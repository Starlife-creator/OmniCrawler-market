# 组件验收：配方、运行、业务结果分别记录

市场的 `components-runnable` 对普通提交跟随主仓 main，但先解析并固定安装完整的主仓提交；手动发版复验可传 `host_commit`（40 位 SHA）。报告中的 host_commit、market_commit、catalog_sha256、Python ABI、OS 和机器架构标明这一次**究竟验证了哪组代码与字节**。只在当前 runner 生效。固定提交不符、查不到 host_commit、或从有改动的主仓工作树验固定版本时，在下载组件前失败。无 Git/Python 溯源信息记为 null。

旧字段 `ran_ok` 为兼容保留，表示「满足本配方声明」，不能用来统计引擎实际完成 OCR 的数量。看 `evidence_level`：`not_run_builtin` 未测、`installation_only` 仅装配、`entry_only` 仅入口存在、`declared_worker_smoke` 执行了配方定义的 worker 检查、`not_completed` 未达到声明（看失败阶段）。Windows、Linux、macOS 的发行归档 smoke 属于主仓的另一份报告；不要用一份 Ubuntu 结果替其他机器验收。

## 断网、空缓存像素复验（Linux x86_64 验过）

用普通权限，在已拒绝创建 IPv4/IPv6 socket、且此限制子进程也继承的 Linux CI 中运行；脚本不自行修改系统策略。用 *宿主已信任* 的公钥核对本地正式目录，用已有、按哈希命名的构件缓存进行严格本地组装。它不会自动准备模型或下载。示例：

```sh
PYTHONPATH=/abs/release-host/src python validation/components/offline_ocr.py \
  --market . --trusted-key /abs/release-host/configs/plugin_trust.pub.pem \
  --cache /abs/sha256-cache --report ocr-pixels.json
```

每个引擎单独使用一个空模型缓存。Latin fixture 是合成的 “OMNI 42” 图像（验收为大写去空格的 `OMNI42`）；中文 fixture 是“中文测试”。仅将像素结果正确计为通过；即使能导入、轮子或签名都正确，缺权重/识别错误/超时也不计通过，返回非零。纯 chi_sim 只在系统 Tesseract 与正式语言数据实际配合识字时记录此能力。其他四项使用已逐文件核验的 wheel 独立解释器验证**库的识字能力**，不是工作台原生签名 .ocp 端到端，更不是某个平台全部通过。默认不收集任何用户文档。

要把现在缺少的模型列为可完整离线使用，需要单独确认具体模型、来源、再分发许可、版本、字节大小和独立 SHA-256，再按目标 OS/架构进行透明的已预置模型正例。不要用联网的第一次成功、同名缓存、只检查权重文件存在或全局改信任策略代替这些验收。
