# 数据质量校验

需要 OmniCrawler 1.3.1 或更新版本。插件以子进程运行，Windows 默认严格隔离模式当前会拒绝启动。

启用后，插件在 before_export 中分页读取本次运行记录，检查必填字段、重复键和异常内容。默认报告问题，任务可通过 fail_on 指定阻断条件。

~~~yaml
plugins:
  hook_options:
    validate-items:
      required: [title]
      key_field: id
      fail_on: [missing]
~~~

记录读取需要 records:read 授权。交付摘要显示实际检查总数、命中次数与位置，重复键仅计数。processor.process 可验证 JSON 对象或数组，原批次入口 processor.validate 仍可使用。


1.2.1 未签名源码候选，基于已发布的 1.2.0。仅订阅 before_export，不启动无关回调。须配合支持 hook_events 的主仓源码；原有兼容下限和 records:read 授权不降低。按当前 run_id 分页核对完整输入、只在报告内展示前 100 个缺失/异常行位置，计数和阻断仍覆盖全部；重复项仅显示数量。写错 fail_on / required 等配置会报错，避免假绿。此候选未发布，不代表旧正式包已变更。
