# JSON Schema 子集校验

在入库前用一份**声明式 schema** 卡住坏记录，而不是每换一个源就改一次 Python 校验函数。

## 解决什么问题

上游字段缺失、类型漂移（数字变字符串）、枚举值改拼写，是采集里最常见的
"看起来有值但下游算错"的来源。这类错误**不会抛异常**，只会在报表里表现为
一堆 `NaN` 或空列。

## 支持的子集（刻意小）

`type` · `properties` · `required` · `enum` · `pattern` ·
`minimum` / `maximum` · `minLength` / `maxLength` · `items`

## 判据与边界

- **不实现** `$ref` / `oneOf` / `allOf` —— 那需要完整解析器，而我们只要
  拦住明显坏的记录。写不出来的关键字报 `unsupported_keywords`，**不静默忽略**。
- **校验失败不丢数据**：坏记录原样保留并附 `_schema_errors`（含 JSON Pointer
  路径），由调用方决定丢弃还是转人工。
- 未知注解关键字（`title` / `examples`）只警告不报错 —— 免得上游加了注释字段
  就整批红。

## 输出

`records` + `invalid` / `valid` 计数 + `by_error` 分类统计
+ `unsupported_keywords`。
