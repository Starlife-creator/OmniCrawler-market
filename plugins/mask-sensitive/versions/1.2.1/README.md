# mask-sensitive · 1.2.1

手动与 standalone 入口的 keep 都取 0–10；0 表示完全掩盖。host 引擎仍以宿主交付策略为准，不接受本地覆盖。

源码候选，尚未签名或进入当前市场。基线：mask-sensitive@1.2.0。

# 敏感数据脱敏

需要 OmniCrawler 1.3.1 或更新版本。插件以子进程运行，Windows 默认严格隔离模式当前会拒绝启动。

默认通过宿主的 privacy.redact 处理 JSON 处理器或逐条变换器收到的记录及证据，沿用用户选择的交付规则。处理器或变换器选项可以指定 engine: standalone，使用插件自身规则。

processor.process 接受 JSON 对象、对象数组或 items 数组。item_key 可指定包装字段名。transformer.transform 接受一条宿主记录并返回处理后的记录。手动批处理仍支持 processor.mask。新版手动密钥代号采用 HMAC-SHA256，旧版与新版生成的代号不同。

宿主模式需要 privacy.redact 能力。选择逐条变换器会处理进入本地记录的数据。仅需要脱敏交付副本时，在主程序交付设置启用策略即可。
