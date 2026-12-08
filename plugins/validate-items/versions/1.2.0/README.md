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
