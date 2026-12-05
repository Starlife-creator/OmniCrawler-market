#!/usr/bin/env python3
"""Keep catalog and submission validators aligned on public plugin contracts.

P1-1/P2-3/P2-6/P2-7：权限、能力名、许可白名单、ID/用户名/域名正则两侧必须同集合
同形态——投稿器保持自包含（不 import 市场库），故由本策略脚本做双侧相等断言，
任一侧漂移即 CI 红。
"""

from __future__ import annotations

from catalog_lib import paths as market_paths
from catalog_lib.common import (
    ALLOWED_CAPABILITIES,
    ALLOWED_PLUGIN_PERMISSIONS,
    HOST_OPERATION_BY_PLUGIN_TYPE,
    LICENSE_ALLOWLIST,
    OFFICIAL_PLUGIN_TYPES,
)
from validate_submission import (
    ALLOWED_CAPABILITIES as SUBMISSION_CAPABILITIES,
)
from validate_submission import (
    HOST_OPERATION_BY_PLUGIN_TYPE as SUBMISSION_HOST_OPERATIONS,
)
from validate_submission import (
    ALLOWED_PLUGIN_PERMISSIONS as SUBMISSION_PERMISSIONS,
)
from validate_submission import (
    DOMAIN_RE as SUBMISSION_DOMAIN_RE,
)
from validate_submission import (
    LICENSE_ALLOWLIST as SUBMISSION_LICENSES,
)
from validate_submission import (
    PLUGIN_ID_RE as SUBMISSION_PLUGIN_ID_RE,
)
from validate_submission import (
    TEMPLATE_ID_RE as SUBMISSION_TEMPLATE_ID_RE,
)
from validate_submission import (
    USERNAME_RE as SUBMISSION_USERNAME_RE,
)

DECLARATIVE_TYPES = {"resource_provider", "view"}
DECLARATIVE_PERMISSIONS = {
    "resources:read",
    "surfaces:background",
    "render:local",
    "render:scripted",
}

# P2-7：双侧正则形态必须一致（投稿器自包含镜像副本，防止再次分叉出第二条规则轨）。
REGEX_PAIRS = (
    ("plugin_id", market_paths.PLUGIN_ID_RE, SUBMISSION_PLUGIN_ID_RE),
    ("template_id", market_paths.TEMPLATE_ID_RE, SUBMISSION_TEMPLATE_ID_RE),
    ("username", market_paths.USERNAME_RE, SUBMISSION_USERNAME_RE),
    ("domain", market_paths.DOMAIN_RE, SUBMISSION_DOMAIN_RE),
)


def main() -> int:
    missing_types = DECLARATIVE_TYPES - OFFICIAL_PLUGIN_TYPES
    missing_catalog = DECLARATIVE_PERMISSIONS - ALLOWED_PLUGIN_PERMISSIONS
    missing_submission = DECLARATIVE_PERMISSIONS - SUBMISSION_PERMISSIONS
    drift_permissions = ALLOWED_PLUGIN_PERMISSIONS ^ SUBMISSION_PERMISSIONS
    drift_capabilities = ALLOWED_CAPABILITIES ^ SUBMISSION_CAPABILITIES
    drift_licenses = LICENSE_ALLOWLIST ^ SUBMISSION_LICENSES
    drift_regexes = [
        name for name, market, submission in REGEX_PAIRS
        if market.pattern != submission.pattern
    ]
    # B2-2：宿主操作名清单两侧必须**逐项相等**（不是包含、不是交集）。
    # 这张表决定「插件声明了 X 类型就必须认某个操作名」，两侧漂移意味着
    # 「投稿器放行的插件在 catalog 生成时被拒」或反之 —— 症状都不指向根因。
    #
    # ★ **空集合判红**：任一侧为空都会让下面的差集断言恒真（两侧都空 ⇒ 相等）。
    host_op_keys = set(HOST_OPERATION_BY_PLUGIN_TYPE)
    submission_op_keys = set(SUBMISSION_HOST_OPERATIONS)
    drift_host_op_keys = host_op_keys ^ submission_op_keys
    drift_host_op_values = sorted(
        name for name in host_op_keys & submission_op_keys
        if set(HOST_OPERATION_BY_PLUGIN_TYPE[name]) != set(SUBMISSION_HOST_OPERATIONS[name])
    )
    if not host_op_keys or not submission_op_keys:
        raise SystemExit(
            "宿主操作名清单有一侧为空 —— 空集合会让双侧相等断言恒真，必须判红。"
            f"catalog={len(host_op_keys)}, submission={len(submission_op_keys)}"
        )
    if (
        missing_types
        or missing_catalog
        or missing_submission
        or drift_permissions
        or drift_capabilities
        or drift_licenses
        or drift_regexes
        or drift_host_op_keys
        or drift_host_op_values
    ):
        raise SystemExit(
            "插件 schema 策略不一致: "
            f"types={sorted(missing_types)}, catalog={sorted(missing_catalog)}, "
            f"submission={sorted(missing_submission)}, "
            f"permissions_drift={sorted(drift_permissions)}, "
            f"capabilities_drift={sorted(drift_capabilities)}, "
            f"license_drift={sorted(drift_licenses)}, "
            f"regex_drift={sorted(drift_regexes)}, "
            f"host_operation_keys_drift={sorted(drift_host_op_keys)}, "
            f"host_operation_values_drift={drift_host_op_values}"
        )
    print(
        "OK schema policy: types/permissions, capabilities, license allowlist, "
        "host operation map and ID/domain regexes aligned"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
