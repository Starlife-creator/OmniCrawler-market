# 本地终态通知预览

本候选与旧市场包不同：它不承诺自动推送。将 JSON 事件（例如 {"task_id":"sample","status":"succeeded","succeeded":2}）交给处理器，产物是 notification_preview，delivery_status 固定为 preview_only。运行中、待排队的事件预期为零条，未知状态明确报错；没有凭据、请求或已投递回执。

宿主的 after_run 并不消费插件返回的网络请求。监控变化与记录变化已有独立、须显式配置的宿主通知机制，不能代替“每次任务完成均推送”。需要后一项时，应先定义受审计的宿主事件和可撤销授权；不要给本插件添加直接出网权限。旧的手动 hook.task_finished 保留为描述生成器，宿主不会把它作为正式生命周期入口调用。

基线 notify-webhook@1.1.0，当前仅未签名源码候选。
