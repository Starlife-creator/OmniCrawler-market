"""Identify the actual component verifier's host; never write URLs, keys or local paths."""
from __future__ import annotations

import hashlib
import json
import platform
import re
import subprocess
import sys
from importlib import metadata
from pathlib import Path

_COMMIT = re.compile(r"[0-9a-f]{40}")


def _git(directory: Path, *args: str) -> str | None:
    try:
        result = subprocess.run(["git", "-C", str(directory), *args], capture_output=True,
                                text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def _checkout(path: Path) -> tuple[str | None, bool | None, bool | None]:
    """Return commit, dirtiness, and tracking (None if a known checkout cannot be checked)."""
    top = _git(path.parent, "rev-parse", "--show-toplevel")
    if not top:
        return None, None, False
    base = Path(top).resolve()
    try:
        relative = path.resolve().relative_to(base).as_posix()
    except ValueError:
        return None, None, None
    tracked = _git(base, "ls-files", "--", f":(literal){relative}")
    if tracked is None:
        return None, None, None
    if not tracked:
        return None, None, False
    sha = _git(base, "rev-parse", "HEAD")
    dirty = _git(base, "status", "--porcelain", "--untracked-files=no")
    return sha if _COMMIT.fullmatch(sha or "") else None, None if dirty is None else bool(dirty), True


def _installed_commit(module_file: Path) -> str | None:
    """PEP 610 is evidence only when it belongs to the imported package."""
    try:
        dist = metadata.distribution("omnicrawler-platform")
        if Path(dist.locate_file("omnicrawler/__init__.py")).resolve() != module_file:
            return None
        data = json.loads(dist.read_text("direct_url.json") or "{}")
    except (metadata.PackageNotFoundError, OSError, ValueError):
        return None
    info = data.get("vcs_info") if isinstance(data, dict) else None
    sha = info.get("commit_id") if isinstance(info, dict) and info.get("vcs") == "git" else None
    return sha if isinstance(sha, str) and _COMMIT.fullmatch(sha) else None


def provenance(catalog: Path) -> dict:
    import omnicrawler

    host_file = Path(omnicrawler.__file__).resolve()
    host, host_dirty, tracked_host = _checkout(host_file)
    if tracked_host is True:
        host_source = "tracked_checkout"
    elif tracked_host is False:
        host = _installed_commit(host_file)
        host_source = "installed_vcs" if host is not None else "unverified"
    else:
        host_source = "ambiguous_checkout"
    market, market_dirty, _ = _checkout(catalog)
    return {
        "host_commit": host, "host_version": omnicrawler.__version__, "host_commit_source": host_source,
        "host_tracked_dirty": host_dirty, "market_commit": market, "market_tracked_dirty": market_dirty,
        "catalog_sha256": hashlib.sha256(catalog.read_bytes()).hexdigest() if catalog.is_file() else None,
        "os": platform.system(), "machine": platform.machine(),
        "python": platform.python_version(), "python_abi": sys.implementation.cache_tag,
        "scope": "this runner only; recipe smoke is not a business outcome or native-platform matrix",
    }
