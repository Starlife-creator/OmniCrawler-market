# GTFS 本地停靠站清册

离线导入已解压的 GTFS stops.txt。

选中 stops.txt 后试跑并核对站点编号和名称。输入缺少约定列或记录列数不符时会报错。

## 使用范围与离线验收

- 依赖：csv-to-records >=1.0.2。请先在扩展市场中按该 ID 找到可信发布者，安装、启用，再试跑；本模板不会自动安装或启用插件。
- 专项验收本地 stops.txt 和 csv-to-records 插件。内置 HTML/JSON 预览不能替代文件导入。
