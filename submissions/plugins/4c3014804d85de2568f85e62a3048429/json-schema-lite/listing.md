# json-schema-lite · 1.0.2

处理器对输入的 JSON 对象数组或 items 数组按 options.schema 校验，保留原始字段并标注不匹配。没有导出前 hook；需阻断交付请使用 validate-items。

JSON 枚举按 JSON 类型比较，包括数组和对象内的值：true 不等于 1，而 1 和 1.0 等价。拼错的类型、不合法的关键字参数或正则会先报配置错误，即使批次为空。
