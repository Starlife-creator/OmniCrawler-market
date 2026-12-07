# SPDX-License-Identifier: MIT
"""Keep the catalog API for core version constraints; submission tools use the same pure module."""

if "." in (__package__ or ""):
    from ..core_compatibility import (
        CoreRange,
        SemVer,
        compatible_core_bounds,
        core_version_satisfies,
        parse_compatible_core,
    )
else:  # tools/ is on sys.path (e.g. python tools/generate_catalog.py)
    from core_compatibility import (
        CoreRange,
        SemVer,
        compatible_core_bounds,
        core_version_satisfies,
        parse_compatible_core,
    )

__all__ = ["CoreRange", "SemVer", "compatible_core_bounds", "core_version_satisfies", "parse_compatible_core"]
