"""JSON Schema 子集校验：在入库前用一份声明式 schema 卡住坏记录。

## 为什么需要

上游字段缺失、类型漂移（数字变字符串）、枚举值改拼写，是采集里最常见的
"看起来有值但下游算错" 的来源。写 Python 校验函数意味着每换一个源就改一次代码 ——
而 schema 是数据，能跟着模板走。

## 支持的子集（刻意小，够用即止）

- `type`：object / array / string / number / integer / boolean / null
- `properties` / `required`
- `enum`
- `pattern`（正则，仅作用于 string）
- `minimum` / `maximum`（仅作用于 number/integer）
- `minLength` / `maxLength`（仅作用于 string）
- `items`（数组元素统一 schema）

## 判据

- **不实现** `$ref` / `oneOf` / `allOf`：那些需要完整解析器，而我们只要
  "拦住明显坏的记录"。写不出来的 schema 会报 `unsupported`，**不静默忽略**。
- 校验失败**不丢数据**：坏记录原样保留并附 `_schema_errors`（含 JSON Pointer 路径），
  由调用方决定丢弃还是转人工。
- 未知关键字报 warning 而不是 error —— 免得上游加了注解字段就整批红。

## 契约

运行于隔离子进程，**不能 import omnicrawler**；只用标准库；无网络无 IO。
"""

import re

import base64
import json


def _body(payload):
    result = payload["result"]
    return json.loads(base64.b64decode(result["body_b64"], validate=True)), result["final_url"]


def _rows(value):
    rows = value["items"] if isinstance(value, dict) and "items" in value else value
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("输入须为 JSON 对象数组或含 items 数组的对象")
    return rows


PLUGIN_METADATA = {'name': 'json-schema-lite',
 'version': '1.0.2',
 'description': '用 JSON-Schema 子集校验记录，失败不丢数据只附路径级错误',
 'plugin_types': ['processor'],
 'permissions': [],
 'license': 'MIT',
 'execution_mode': 'subprocess',
 'dependencies': []}

_TYPES = {
    "object": dict,
    "array": list,
    "string": str,
    "boolean": bool,
    "null": type(None),
}

#: 本插件认识的 schema 关键字。其余视为注解（warning），不报错。
_KNOWN = {
    "type", "properties", "required", "enum", "pattern",
    "minimum", "maximum", "minLength", "maxLength", "items",
    "title", "description", "$schema", "$comment", "default", "examples",
}


def _pointer(path, token):
    return path + "/" + str(token).replace("~", "~0").replace("/", "~1")


def _same_json(left, right):
    # JSON booleans are not numbers, including in nested arrays and objects.
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, list):
        return isinstance(right, list) and len(left) == len(right) and all(
            _same_json(a, b) for a, b in zip(left, right)
        )
    if isinstance(left, dict):
        return isinstance(right, dict) and left.keys() == right.keys() and all(
            _same_json(value, right[key]) for key, value in left.items()
        )
    return left == right


def _check_schema(schema, path=""):
    """Validate the supported grammar even for missing fields or an empty batch."""
    def check(condition, key, message):
        if not condition:
            raise ValueError("schema " + _pointer(path, key) + ": " + message)

    if not isinstance(schema, dict):
        raise ValueError("schema " + (path or "/") + ": 需要对象")
    if "type" in schema:
        typ = schema["type"]
        check(isinstance(typ, str) and (typ in _TYPES or typ in ("integer", "number")),
              "type", "需要受支持的单一 JSON 类型")
    if "enum" in schema:
        check(isinstance(schema["enum"], list) and bool(schema["enum"]), "enum", "需要非空数组")
    if "required" in schema:
        required = schema["required"]
        check(isinstance(required, list) and all(isinstance(k, str) for k in required)
              and len(set(required)) == len(required), "required", "需要不重复的字符串数组")
    for key in ("minLength", "maxLength"):
        if key in schema:
            check(type(schema[key]) is int and schema[key] >= 0, key, "需要非负整数")
    for key in ("minimum", "maximum"):
        if key in schema:
            check(type(schema[key]) in (int, float), key, "需要数字")
    if "pattern" in schema:
        check(isinstance(schema["pattern"], str), "pattern", "需要正则字符串")
        try:
            re.compile(schema["pattern"])
        except re.error as exc:
            raise ValueError("schema " + _pointer(path, "pattern") + ": " + str(exc)) from exc
    if "properties" in schema:
        props = schema["properties"]
        check(isinstance(props, dict), "properties", "需要对象")
        for key, sub in props.items():
            _check_schema(sub, _pointer(_pointer(path, "properties"), key))
    if "items" in schema:
        _check_schema(schema["items"], _pointer(path, "items"))


def _type_ok(value, expected):
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    py = _TYPES.get(expected)
    if py is None:
        return False
    if expected == "string":
        return isinstance(value, str)
    return isinstance(value, py)


def _validate(value, schema, path, errors):
    if not isinstance(schema, dict):
        return
    expected = schema.get("type")
    if isinstance(expected, str) and not _type_ok(value, expected):
        errors.append({"path": path or "/", "error": "type", "expected": expected,
                       "actual": type(value).__name__})
        return
    if "enum" in schema and isinstance(schema["enum"], list):
        if not any(_same_json(value, option) for option in schema["enum"]):
            errors.append({"path": path or "/", "error": "enum",
                           "expected": schema["enum"][:10], "actual": value})
    if isinstance(value, str):
        pattern = schema.get("pattern")
        if isinstance(pattern, str):
            try:
                if re.search(pattern, value) is None:
                    errors.append({"path": path or "/", "error": "pattern",
                                   "expected": pattern})
            except re.error as exc:
                errors.append({"path": path or "/", "error": "bad-pattern",
                               "expected": pattern, "detail": str(exc)})
        if isinstance(schema.get("minLength"), int) and len(value) < schema["minLength"]:
            errors.append({"path": path or "/", "error": "minLength",
                           "expected": schema["minLength"], "actual": len(value)})
        if isinstance(schema.get("maxLength"), int) and len(value) > schema["maxLength"]:
            errors.append({"path": path or "/", "error": "maxLength",
                           "expected": schema["maxLength"], "actual": len(value)})
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if isinstance(schema.get("minimum"), (int, float)) and value < schema["minimum"]:
            errors.append({"path": path or "/", "error": "minimum",
                           "expected": schema["minimum"], "actual": value})
        if isinstance(schema.get("maximum"), (int, float)) and value > schema["maximum"]:
            errors.append({"path": path or "/", "error": "maximum",
                           "expected": schema["maximum"], "actual": value})
    if isinstance(value, dict):
        props = schema.get("properties")
        if isinstance(props, dict):
            for name, sub in props.items():
                if name in value:
                    _validate(value[name], sub, _pointer(path, name), errors)
        for name in schema.get("required") or []:
            if isinstance(name, str) and name not in value:
                errors.append({"path": _pointer(path, name), "error": "required"})
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        for index, item in enumerate(value):
            _validate(item, schema["items"], f"{path}/{index}", errors)


def _unknown_keys(schema, path, warnings):
    if not isinstance(schema, dict):
        return
    for key in schema:
        if key not in _KNOWN:
            warnings.append({"path": path or "/", "keyword": key})
    for name, sub in (schema.get("properties") or {}).items():
        _unknown_keys(sub, _pointer(path, name), warnings)
    if isinstance(schema.get("items"), dict):
        _unknown_keys(schema["items"], f"{path}/[]", warnings)


def validate_record(record, schema):
    _check_schema(schema)
    return _record_errors(record, schema)


def _record_errors(record, schema):
    errors = []
    _validate(record, schema, "", errors)
    return errors


def handle(operation, payload):
    if operation == "processor.process":
        value, url = _body(payload)
        schema = payload.get("options", {}).get("schema")
        if not isinstance(schema, dict):
            raise ValueError("需要 options.schema 对象")
        _check_schema(schema)
        warnings = []
        _unknown_keys(schema, "", warnings)
        if warnings:
            raise ValueError("schema 包含未实现的关键字")
        records = []
        for row in _rows(value):
            errors = _record_errors(row, schema)
            if errors and "_schema_errors" in row:
                raise ValueError("输入已经含有 _schema_errors，不能覆盖")
            data = {**row, "_schema_errors": errors} if errors else row
            records.append({"source_url": url, "record_type": "validated", "data": data})
        return {"records": records}
    if operation in ("validate", "process"):
        records = payload.get("records") or payload.get("items") or []
        schema = payload.get("schema")
        if not isinstance(schema, dict):
            return {"records": records, "invalid": 0,
                    "problems": ["缺少 schema（需要一份 JSON-Schema 子集对象）"]}
        _check_schema(schema)
        warnings = []
        _unknown_keys(schema, "", warnings)

        out = []
        invalid = 0
        by_error = {}
        for item in records:
            if not isinstance(item, dict):
                out.append(item)
                continue
            errors = _record_errors(item, schema)
            enriched = dict(item)
            if errors:
                invalid += 1
                enriched["_schema_errors"] = errors
                for entry in errors:
                    by_error[entry["error"]] = by_error.get(entry["error"], 0) + 1
            out.append(enriched)
        return {
            "records": out,
            "invalid": invalid,
            "valid": len(out) - invalid,
            "by_error": by_error,
            "unsupported_keywords": warnings,
        }
    return {"operation": operation}
