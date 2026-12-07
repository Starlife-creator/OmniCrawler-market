"""Turn one Open-Meteo hourly response into records without changing values."""
from base64 import b64decode
import json

PLUGIN_METADATA = {
    "id": "hourly-weather-rows",
    "name": "Open-Meteo 逐小时记录",
    "version": "1.0.0",
    "description": "把 Open-Meteo 单地点逐小时平行数组转换成逐行记录。",
    "plugin_types": ["processor"],
    "permissions": [],
    "execution_mode": "subprocess",
    "dependencies": [],
    "license": "MIT",
    "compatible_core": ">=1.3.0",
}
_HOURLY_FIELDS = ("time", "temperature_2m", "precipitation", "wind_speed_10m")


def to_hourly_rows(payload):
    if not isinstance(payload, dict):
        raise ValueError("需要单个地点的 Open-Meteo JSON 对象")
    hourly = payload.get("hourly")
    units = payload.get("hourly_units")
    if not isinstance(hourly, dict) or not isinstance(units, dict):
        raise ValueError("天气响应缺少 hourly 或 hourly_units 对象")
    columns = [hourly.get(field) for field in _HOURLY_FIELDS]
    if any(not isinstance(column, list) for column in columns):
        raise ValueError("逐时预报缺少必需列")
    if len({len(column) for column in columns}) != 1:
        raise ValueError("逐时预报的列长度不一致")
    if any(not isinstance(units.get(field), str) or not units[field] for field in _HOURLY_FIELDS):
        raise ValueError("逐时预报缺少单位")
    location = {name: payload[name] for name in ("latitude", "longitude", "timezone", "utc_offset_seconds")
                if name in payload}
    if not isinstance(location.get("timezone"), str) or not location["timezone"]:
        raise ValueError("逐时预报缺少时区")
    return [{**location, **dict(zip(_HOURLY_FIELDS, values, strict=True)),
             "units": {field: units[field] for field in _HOURLY_FIELDS}}
            for values in zip(*columns, strict=True)]


def handle(operation, payload):
    if operation == "processor.process":
        result = payload["result"]
        raw = b64decode(result["body_b64"], validate=True)
        return {"records": [
            {"source_url": result["final_url"], "record_type": "weather_hour", "data": row}
            for row in to_hourly_rows(json.loads(raw))
        ]}
    return {"error": "unsupported_operation"}
