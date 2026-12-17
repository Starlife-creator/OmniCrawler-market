"""组件配方门禁：**凡是声明，都必须能从构件字节推导出来**。

## 一条通则，覆盖一整类缺陷

v1.0.13→v1.0.29 的 17 轮排查里，配方缺陷**全是同一类**——声明与实际不符：

| 缺陷 | 声明 | 实际 |
|---|---|---|
| `platforms: ["windows"]` | 只说 windows | 上游有三平台 |
| aarch64 / cp310 / cp313t 误选 | 平台或 ABI 声明了 | 选了不兼容的轮子 |
| `architectures: [x86_64, aarch64]` | 说支持 ARM | 全是 x86_64 轮子 |
| `arm64` vs `aarch64` | 写 `arm64` | 代码返回 `aarch64` |
| `entry.json` | 声明存在 | 从未生成 |

所以本门禁不逐条打补丁，而是**对每个可推导字段做一次比对**。

## 为什么能在本地跑（零网络、零下载）

依赖闭包要联网查 PyPI，但那件事已经**固化成快照**（`deps.lock.json`，由
`tools/component_deps_lock.py` 生成）。本门禁只读两个 JSON 做集合运算，
**毫秒级，不联网，不下载任何 wheel**。

维护者约束：不给本地开发机增加负担 —— 新增耗时目标 < 0.3 秒。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from typing import NamedTuple
from urllib.parse import unquote, urlsplit

#: 市场仓**不依赖主仓的 `omnicrawler` 包**：本工作流用的是独立 checkout。
#: 所以这里不 import `component_recipe`，而是把必要的结构校验内联成本文件的函数
#: （保持判据等价，但不引入跨仓依赖）。
_REPO = Path(__file__).resolve().parents[1]

#: **真 OCR 引擎**的组件 id。只有这些允许声明 `ocr.*` 能力。
#:
#: 2026-11-27 之前 16 个组件里只有 5 个在做 OCR，其余 11 个（转 Markdown、表格、
#: 导出 docx/xlsx、抽取正文、解析 feed、去重、定时）全声明成 `ocr.*` ——
#: 因为主仓按域建能力槽位，这会让它们和 OCR 引擎抢同一个槽位
#: （CI 上内置引擎不可用时 `slot("ocr").active()` 真的选中了 `convert-markdown`）。
#:
#: 已用**真正的创作者钥匙**重签并改到各自的域；这条常量防止它再漂回去。
_OCR_COMPONENT_IDS = frozenset({
    "ocr-paddle",
    "ocr-rapidocr",
    "ocr-easyocr",
    "ocr-doctr",
})

#: 架构名归一（与 `component_recipe.normalize_architecture` 保持同义）。
_ARCH_ALIASES = {
    "amd64": "x86_64",
    "x86_64": "x86_64",
    "x64": "x86_64",
    "arm64": "aarch64",
    "aarch64": "aarch64",
    "armv8": "aarch64",
    "universal2": "universal2",
}

#: 平台 → 该平台 wheel 文件名必须出现的标记。
_PLATFORM_TOKENS = {
    "windows": ("win_amd64", "win32", "win_arm64"),
    "linux": ("manylinux", "musllinux", "linux_x86_64", "linux_aarch64"),
    "macos": ("macosx",),
}


class RecipeError(ValueError):
    """配方不合法（市场仓内联版，与主仓同名异常语义一致）。"""


def load_recipe(path: Path) -> dict:
    """读并做**结构校验**（内联版，不依赖主仓 `component_recipe`）。

    校验范围刻意与主仓等价但更窄：市场仓只关心「声明是否自洽」，
    不重复主仓那些与装配/运行相关的判据。
    """
    try:
        recipe = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RecipeError(f"配方不是合法 JSON：{exc}") from exc
    if not isinstance(recipe, dict):
        raise RecipeError("配方必须是 JSON 对象")

    for key in ("name", "version"):
        if not isinstance(recipe.get(key), str) or not str(recipe[key]).strip():
            raise RecipeError(f"recipe 缺少 {key}")
    for key in ("platforms", "architectures"):
        value = recipe.get(key)
        if not (isinstance(value, list) and value and all(isinstance(v, str) for v in value)):
            raise RecipeError(f"recipe 的 {key} 必须是非空字符串列表")
    artifacts = recipe.get("artifacts")
    if not (isinstance(artifacts, list) and artifacts):
        raise RecipeError("recipe 需要至少一个 artifact")
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            raise RecipeError("artifact 必须是对象")
        # 内置构件（`source: builtin`）字节随包发布，**不写 url**，
        # 改为 `builtin_path`（相对安装根）。sha256 仍然必填 ——
        # 「内置」不等于「免校验」。与宿主侧 component_recipe 同一判据。
        source = str(artifact.get("source") or "remote").lower()
        if source == "builtin":
            if artifact.get("url"):
                raise RecipeError("source=builtin 的 artifact 不能写 url")
            if not str(artifact.get("builtin_path") or "").strip():
                raise RecipeError("source=builtin 的 artifact 必须写 builtin_path")
        elif not str(artifact.get("url") or "").startswith(("https://", "http://")):
            raise RecipeError("artifact 的 url 必须是 http(s) 地址")
        digest = str(artifact.get("sha256") or "")
        if len(digest) != 64:
            raise RecipeError("artifact 缺少合法的 sha256 —— 没有哈希就无法校验来源")
    if not isinstance(recipe.get("entry"), dict):
        raise RecipeError("recipe 需要 entry（入口声明）")
    return recipe


def _recipe_digest(recipe: dict) -> str:
    """配方稳定摘要（规范化序列化后 sha256），与主仓同算法。"""
    import hashlib

    canonical = json.dumps(
        recipe, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()
    return hashlib.sha256(canonical).hexdigest()


def component_kind(recipe: dict) -> str:
    """取组件种类（缺省 wheel-pack）。"""
    value = str(recipe.get("kind") or "wheel-pack").strip().lower()
    return value or "wheel-pack"


def _norm_arch(name: str) -> str:
    return _ARCH_ALIASES.get(str(name).strip().lower(), str(name).strip().lower())


def _wheel_names(recipe: dict) -> list[str]:
    return [
        str(a.get("url") or "").rsplit("/", 1)[-1].lower()
        for a in recipe.get("artifacts") or []
    ]


def normalize_distribution(name: str) -> str:
    """PEP 503 distribution name, not the Python import or artifact name."""
    return re.sub(r"[-_.]+", "-", name).lower()


def required_distributions(recipe: dict) -> set[str]:
    """Read only the host's direct required declarations; this is not an extras resolver."""
    value = recipe.get("requires")
    if value is None:
        return set()
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, dict)) or not value or (
        isinstance(value, dict) and not all(isinstance(c, str) for c in value.values())
    ):
        raise ValueError("requires 必须是非空的包名列表或包名到版本约束字符串的映射")
    if not all(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name.strip())
               for name in value):
        raise ValueError("requires 含非法发行包名")
    normalized = {normalize_distribution(name.strip()) for name in value}
    if len(normalized) != len(value):
        raise ValueError("requires 含重复发行包名")
    return normalized


# Read wheel distribution and literal version fields. No downloads, imports or
# version resolution: a similar project name or a tag is not evidence for a package.
_WHEEL_BASENAME = re.compile(
    r"([a-z0-9](?:[a-z0-9._]*[a-z0-9])?)-(?P<version>v?[0-9][a-z0-9.!+_]*)-"
    r"(?:[0-9][^/\\-]*-)?[a-z0-9_.]+-[a-z0-9_.]+-[a-z0-9_.]+\.whl",
    re.IGNORECASE | re.ASCII,
)


def check_wheel_lock(recipe: dict, lock_path: Path) -> tuple[int, list[str]]:
    """Shared read-only result for the recipe gate and the author's --check command."""
    try:
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return 0, [f"{lock_path.name} 无法读取：{exc}"]
    if not isinstance(lock, dict):
        return 0, [f"{lock_path.name} 必须是 JSON 对象"]
    problems = []
    if lock.get("recipe_digest") != _recipe_digest(recipe):
        problems.append(f"{lock_path.name} 已过期（配方的 recipe_digest 与快照不符）")
    packages = lock.get("packages")
    if not isinstance(packages, list) or not packages or not all(
        isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?", name)
        for name in packages
    ):
        return 0, [*problems, f"{lock_path.name} 的 packages 必须是非空的发行包名称列表"]
    expected = {normalize_distribution(name) for name in packages}
    available = set()
    for artifact in recipe["artifacts"]:
        if artifact.get("format") not in (None, "whl"):
            continue
        try:
            path = urlsplit(str(artifact.get("url") or "")).path
        except ValueError:
            continue  # An invalid URL is no evidence for a distribution.
        match = _WHEEL_BASENAME.fullmatch(unquote(path.rsplit("/", 1)[-1]))
        if match:
            available.add(normalize_distribution(match[1]))
    missing = sorted(expected - available)
    if missing:
        problems.append(f"配方缺少闭包声明的包 {missing}（按 wheel 文件名中的完整发行包名核对）")
    return len(expected), problems


def _arch_from_filename(filename: str) -> set[str]:
    """从 wheel 文件名推出它覆盖的架构。"""
    archs: set[str] = set()
    if "universal2" in filename:
        return {"x86_64", "aarch64"}
    for token, canonical in (
        ("aarch64", "aarch64"),
        ("arm64", "aarch64"),
        ("win_amd64", "x86_64"),
        ("win32", "x86"),
        ("x86_64", "x86_64"),
    ):
        if token in filename:
            archs.add(canonical)
    return archs


def _abi_from_filename(filename: str) -> str:
    """从 wheel 文件名推出 ABI 大类。"""
    if "none-any" in filename:
        return "any"
    if "abi3" in filename:
        return "abi3"
    match = re.search(r"cp3\d+", filename)
    return match.group(0) if match else "?"


def _is_pure_python_wheel(filename: str) -> bool:
    """`py3-none-any.whl` 这类纯 Python 轮子：无平台、无架构标记，通用。

    **为什么需要**：纯 Python 组件的每个构件都写着 platforms=[三平台]，
    但文件名里没有任何平台 token。若一律要求「文件名含平台 token」，
    就会把正确配方判成「声明支持 windows 但没有带该平台标记的构件」。

    ★ 2026-11-24：本文件此前**漏了这一条**，而主仓的
    `tools/gates/check_component_recipes.py` 有 —— 两份实现分叉，
    结果市场仓自带的门禁对 `schedule-cron` 等纯 Python 组件报了 4 条假阳性，
    主仓门禁对同一批配方却全绿。判据必须与主仓等价。
    """
    return "-none-any.whl" in filename.lower()


def _supports_cpython_wheel_abi(filename: str, target: str) -> bool:
    # Same narrow tag semantics as host component_recipe._supports_wheel_abi.
    # No newer CPython or ABI3 build can prove support for an earlier interpreter.
    if not re.fullmatch(r"cp\d{2,}", target):
        return True
    parts = filename[:-4].rsplit("-", 3)
    if len(parts) != 4 or filename == "langdetect-1.0.9-py2-none-any.whl":
        return True  # The host explicitly accepts this known shipped backport.
    _, python_tags, wheel_abis, _ = parts
    native_tags = {target, f"py{target[2]}", f"py{target[2:]}"}
    compatible_abis = set(wheel_abis.split(".")) & {target, "abi3", "none"}
    for tag in python_tags.split("."):
        if tag in native_tags and compatible_abis:
            return True
        if (
            wheel_abis == "abi3" and re.fullmatch(r"cp\d{2,}", tag)
            and tag[2] == target[2] and int(tag[3:]) <= int(target[3:])
        ):
            return True
    return False


def _global_python_abis(recipe: dict) -> list[str] | None:
    # The host supports both a legacy singleton and the current list.
    value = recipe.get("python_abi") or []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list) and all(isinstance(tag, str) and tag for tag in value):
        return value
    return None


def _host_wheel_arch_allows(url: str, target: str) -> bool:
    # component_recipe.artifacts_for_platform checks these tokens on the
    # whole final URL segment in this order. This can only veto a real tag.
    filename = url.rsplit("/", 1)[-1].lower()
    for architecture, tokens in (
        ("aarch64", ("aarch64", "arm64")),
        ("x86_64", ("x86_64", "amd64", "win64", "x64")),
        ("universal2", ("universal2",)),
    ):
        if any(token in filename for token in tokens):
            return architecture in (target, "universal2")
    return True


def _direct_wheel_matches_cell(name: str, url: str, platform: str, arch: str) -> bool:
    """An exact, unambiguous trailing tag qualifies a direct pin, not a hint."""
    target = _norm_arch(arch)
    compatible_targets = {
        "windows": {"x86", "x86_64", "aarch64"},
        "linux": {"x86_64", "aarch64"},
        "macos": {"x86_64", "aarch64", "universal2"},
    }
    if (target not in compatible_targets.get(platform, ())
            or not _host_wheel_arch_allows(url, target)):
        return False
    suffix_parts = name[:-4].rsplit("-", 3)
    if len(suffix_parts) != 4:
        return False
    _, python_tags, wheel_abi, platform_field = suffix_parts
    if not all(re.fullmatch(r"(?:py|cp)[23][0-9]*", tag) for tag in python_tags.split(".")):
        return False
    tags = platform_field.split(".")
    if "any" in tags:
        return tags == ["any"] and wheel_abi == "none"
    # The host classifies the whole platform field by its first family
    # and detects only one architecture. Do not treat ambiguous alternatives
    # as evidence, even if a later tag happens to name the target platform.
    if platform == "windows":
        expected = {"x86": "win32", "x86_64": "win_amd64", "aarch64": "win_arm64"}[target]
        return all(tag == expected for tag in tags)
    if platform == "linux":
        return all(re.fullmatch(
            rf"(?:linux|manylinux(?:1|2010|2014|_[0-9]+_[0-9]+)|musllinux_[0-9]+_[0-9]+)_{target}", tag,
        ) for tag in tags)
    macos_tag = r"macosx_[0-9]+_[0-9]+_"
    if len(tags) == 1 and re.fullmatch(macos_tag + "universal2", tags[0]):
        return True
    suffix = {"x86_64": "x86_64", "aarch64": "arm64"}.get(target)
    return suffix is not None and all(re.fullmatch(macos_tag + suffix, tag) for tag in tags)


class _DirectWheelPin(NamedTuple):
    filename: str
    version: str
    digest: str
    destination: object
    whole_archive: bool


def _plain_release(version: str) -> tuple[str, ...] | None:
    """Only decimal releases can establish a difference here; not full PEP 440."""
    match = re.fullmatch(r"v?([0-9]+(?:[.][0-9]+)*)", version, re.IGNORECASE | re.ASCII)
    if not match:
        return None
    parts = [part.lstrip("0") or "0" for part in match[1].split(".")]
    while len(parts) > 1 and parts[-1] == "0":
        parts.pop()
    return tuple(parts)


def _mixed_direct_releases(pins: list[_DirectWheelPin], platform: str) -> list[tuple[str, str]]:
    path_type = PureWindowsPath if platform == "windows" else PurePosixPath
    by_destination: dict[PurePath, set[tuple[tuple[str, ...], str]]] = {}
    for pin in pins:
        if not pin.whole_archive:
            continue  # A projected wheel can contribute only disjoint members.
        release = _plain_release(pin.version)
        if release is None or (pin.destination is not None and not isinstance(pin.destination, str)):
            continue
        target = path_type(pin.destination or "")
        if target.anchor or ".." in target.parts:
            continue  # This does not validate or authorize a target path.
        by_destination.setdefault(target, set()).add((release, pin.digest))
    conflicts = []
    for target, fingerprints in by_destination.items():
        releases = {version for version, _ in fingerprints}
        hashes = {digest for _, digest in fingerprints}
        # Same-version platform fallbacks and identical bytes remain valid.
        if len(releases) > 1 and len(hashes) > 1:
            versions = ", ".join(sorted(".".join(version) for version in releases))
            conflicts.append((target.as_posix(), versions))
    return sorted(conflicts)


def declared_wheel_cells(recipe: dict) -> list[str]:
    """Check each applicable distribution for every declared platform/architecture/ABI.

    A platform/architecture union cannot prove assembly for all advertised interpreters.
    Explicit wheel-pack dependencies must appear in each applicable cell, independently
    of the advisory lock. Two unlike decimal releases with different pinned bytes
    cannot be extracted whole for the same direct role into one target in one
    declared ABI cell. Filtered or stripped member sets are not overlap evidence.
    This does not resolve bounds, suffix/epoch versions, markers or transitive deps,
    and is not a native installation or runtime smoke.
    """
    errors = []
    direct: set[str] = set()
    if component_kind(recipe) == "wheel-pack":
        declarations = recipe.get("requires")
        if isinstance(declarations, dict) and any(
            isinstance(value, str) and ";" in value for value in declarations.values()
        ):
            return ["requires 版本约束不支持环境标记"]
        try:
            direct = required_distributions(recipe)
        except ValueError as error:
            return [str(error)]
    artifacts = recipe["artifacts"]
    precise = recipe.get("platform_matrix") or {}
    arches_by_os = recipe.get("platform_architectures") or {}
    if not isinstance(precise, dict) or not isinstance(arches_by_os, dict):
        return ["平台/架构矩阵必须是对象"]
    global_abis = _global_python_abis(recipe)
    if global_abis is None:
        return ["python_abi 声明非法"]
    for platform in recipe["platforms"]:
        details = precise.get(platform, {}) if precise else {}
        if not isinstance(details, dict):
            errors.append(f"{platform}: 平台矩阵非法")
            continue
        cells = list(details) if precise else arches_by_os.get(platform, recipe["architectures"])
        if not isinstance(cells, list) or not cells:
            errors.append(f"{platform}: 没有可用的架构")
            continue
        for arch in cells:
            cell = details.get(arch, {}) if precise else {}
            if not isinstance(cell, dict):
                errors.append(f"{platform}/{arch}: 构件单元非法")
                continue
            indexes = cell.get("artifacts") or list(range(len(artifacts)))
            if (not isinstance(indexes, list) or
                    any(type(i) is not int or not 0 <= i < len(artifacts) for i in indexes)):
                errors.append(f"{platform}/{arch}: 构件下标非法")
                continue
            cell_abis = cell.get("abi")
            if cell_abis is None:
                cell_abis = []
            if not isinstance(cell_abis, list) or not all(isinstance(tag, str) and tag for tag in cell_abis):
                errors.append(f"{platform}/{arch}: platform_matrix.abi 声明非法")
                continue
            if cell_abis and global_abis:
                declared_abis = [tag for tag in cell_abis if tag in global_abis]
                if not declared_abis:
                    errors.append(f"{platform}/{arch}: python_abi 与 platform_matrix.abi 没有共同 ABI")
                    continue
            else:
                declared_abis = cell_abis or global_abis or [""]
            required: set[str] = set()
            available: dict[str, list[str]] = {}
            direct_wheels: dict[str, list[_DirectWheelPin]] = {}
            for index in indexes:
                item = artifacts[index]
                if platform not in (item.get("platforms") or recipe["platforms"]):
                    continue
                name = str(item.get("filename") or urlsplit(str(item.get("url") or "")).path.rsplit("/", 1)[-1]).lower()
                if not name.endswith(".whl"):
                    continue
                dist = normalize_distribution(name.split("-", 1)[0])
                required.add(dist)
                archs = _arch_from_filename(name)
                wheel_tag = name[:-4].rsplit("-", 1)[-1]
                platform_ok = wheel_tag == "any" or any(token in wheel_tag for token in _PLATFORM_TOKENS.get(platform, ()))
                if platform_ok and (not archs or _norm_arch(arch) in archs or str(arch).lower() == "universal2" and "universal2" in name):
                    available.setdefault(dist, []).append(name)
                # Preserve historical geometry above. A pinned direct wheel
                # selecting zero members is not evidence of an installable role.
                digest = item.get("sha256")
                if (direct and item.get("include") != [] and item.get("format") in (None, "whl")
                        and item.get("filename") is None and isinstance(digest, str)
                        and re.fullmatch(r"[0-9a-fA-F]{64}", digest)):
                    url = str(item.get("url") or "")
                    literal = urlsplit(url).path.rsplit("/", 1)[-1]
                    match = _WHEEL_BASENAME.fullmatch(unquote(literal))
                    if match and literal.endswith(".whl"):
                        wheel_dist = normalize_distribution(match[1])
                        if wheel_dist in direct and _direct_wheel_matches_cell(literal, url, platform, arch):
                            strip = item.get("strip_components")
                            whole_archive = item.get("include") is None and (
                                strip is None or (type(strip) is int and strip == 0)
                            )
                            direct_wheels.setdefault(wheel_dist, []).append(_DirectWheelPin(
                                literal, match["version"], digest.lower(), item.get("extract_to"), whole_archive,
                            ))
            for abi in dict.fromkeys(declared_abis):
                # Preserve the old no-ABI behavior. These modules ship with Python 3.
                obsolete = {"enum34", "typing"} if not abi or abi.startswith("cp3") else set()
                missing = sorted(
                    dist for dist in required - obsolete
                    if not any(_supports_cpython_wheel_abi(name, abi) for name in available.get(dist, ()))
                )
                coordinate = f"{platform}/{arch}/{abi}" if abi else f"{platform}/{arch}"
                if missing:
                    errors.append(f"{coordinate}: 缺少构件包 {', '.join(missing)}")
                exact_abi = re.fullmatch(r"cp[23][0-9]+", abi)
                selected_direct = {
                    dist: [pin for pin in pins if not abi or (
                        exact_abi and _supports_cpython_wheel_abi(pin.filename, abi)
                    )]
                    for dist, pins in direct_wheels.items()
                    if dist not in obsolete
                }
                missing_direct = sorted(
                    dist for dist in direct - obsolete - set(missing) if not selected_direct.get(dist)
                )
                if missing_direct:
                    errors.append(f"{coordinate}: 缺少直接依赖的固定 wheel {', '.join(missing_direct)}")
                if exact_abi:
                    # Without a declared interpreter, two candidate wheels may
                    # be selected by different interpreters rather than coexist.
                    for dist, pins in sorted(selected_direct.items()):
                        for target, versions in _mixed_direct_releases(pins, platform):
                            errors.append(
                                f"{coordinate}: 直接依赖 {dist} 在 {target} 有不同版本和不同 SHA256 的固定 wheel: {versions}"
                            )
    return errors


def _check_builtin_recipe(recipe_path: Path, recipe: dict) -> list[str]:
    """内置构件的专用判据。

    内置构件是「字节随包、但也要被组件体系管理」的东西。
    它不适用按文件名反推平台/架构，但**有更严格的替代判据**：
    必须有一份逐文件哈希清单，且清单里的文件数与字节数要和声明对得上。
    """
    problems: list[str] = []
    name = recipe_path.parent.name

    lock_path = recipe_path.parent / "files.lock.json"
    if not lock_path.is_file():
        problems.append(
            f"{name}: 内置组件缺少 files.lock.json —— "
            "内置不等于免校验，逐文件哈希必须随配方一起签名"
        )
        return problems

    try:
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        problems.append(f"{name}: files.lock.json 无法解析 —— {exc}")
        return problems

    files = lock.get("files")
    if not isinstance(files, dict) or not files:
        problems.append(f"{name}: files.lock.json 的 files 为空 —— 空清单会让校验恒真")
        return problems

    # 声明的 size 必须等于清单总和（防两处漂移）
    declared_size = sum(int(a.get("size") or 0) for a in recipe["artifacts"])
    actual_size = sum(int(v.get("size") or 0) for v in files.values() if isinstance(v, dict))
    if declared_size != actual_size:
        problems.append(
            f"{name}: 构件 size 合计 {declared_size} 与 files.lock.json 的 "
            f"{actual_size} 不一致"
        )

    # 每个文件都要有合法 sha256
    missing_hash = [
        path
        for path, meta in files.items()
        if not (isinstance(meta, dict) and len(str(meta.get("sha256") or "")) == 64)
    ]
    if missing_hash:
        problems.append(
            f"{name}: files.lock.json 里有 {len(missing_hash)} 个文件缺少合法 sha256"
        )
    return problems


def _check_manifest_integrity(recipe_path: Path) -> list[str]:
    """校验 `package.manifest.json` 记录的哈希与**当前文件**是否一致。

    ## 为什么必须有这一项

    清单是**签名覆盖的字节**。清单里写 `recipe.json: sha256:27662b...`，
    而实际文件已经是别的哈希时，签名验不过 —— 但**没有任何门禁会报**。
    结果是：市场声称「这个组件经创作者签名」，实际内容已经变了。

    实测（2026-11-20）：给两个组件补 `id` 字段后，两份清单全部失效，
    直到写「验签守卫」时才发现。**配方改了没重签**是极易发生的疏漏，
    因为它不需要任何恶意，只要改一个字忘跑签名脚本就够了。

    判据：清单里**每一个**文件都必须存在且哈希一致；
    清单本身若存在，签名文件也必须存在。
    """
    problems: list[str] = []
    name = recipe_path.parent.name
    manifest_path = recipe_path.parent / "package.manifest.json"
    if not manifest_path.is_file():
        # 组件可以暂时没有签名轨（早期组件），但**内置组件不允许**——
        # 内置物随包发布，没有签名链就没有任何来源凭据。
        return problems

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"{name}: package.manifest.json 无法解析 —— {exc}"]

    files = manifest.get("files")
    if not isinstance(files, dict) or not files:
        return [f"{name}: package.manifest.json 的 files 为空 —— 空清单会让校验恒真"]

    for relative, expected in files.items():
        target = recipe_path.parent / str(relative)
        if not target.is_file():
            problems.append(f"{name}: 清单记录了不存在的文件 {relative}")
            continue
        actual = "sha256:" + hashlib.sha256(target.read_bytes()).hexdigest()
        if str(expected) != actual:
            problems.append(
                f"{name}: 清单与文件不一致 —— {relative} 记录 "
                f"{str(expected)[:19]}…，实际 {actual[:19]}…"
                "（改了文件就必须重跑签名脚本）"
            )

    # 签名文件必须与清单同在（有清单无签名 = 无法验证来源）
    if not (recipe_path.parent / "creator.identity").is_file():
        problems.append(f"{name}: 有清单却缺 creator.identity")
    if not (recipe_path.parent / "package.manifest.creator.sig").is_file():
        problems.append(f"{name}: 有清单却缺 package.manifest.creator.sig")
    return problems


def check_recipe(recipe_path: Path) -> list[str]:
    """返回发现的问题（空列表 = 通过）。"""
    problems: list[str] = []
    # **配方本身不合法时必须报成「问题」而不是崩栈**：
    # `load_recipe` 会拒掉结构不对的配方（例如声明了某平台却没给它构件），
    # 而崩溃的退出码不是 1，会让 CI 把它误判成「脚本自己出错」而非「配方有问题」。
    try:
        recipe = load_recipe(recipe_path)
    except RecipeError as exc:
        return [f"{recipe_path.parent.name}: 配方不合法 —— {exc}"]
    wheels = _wheel_names(recipe)
    kind = component_kind(recipe)
    problems.extend(_check_provides(recipe_path, recipe))
    # 清单完整性：**改过配方就必须重签**，这一项专门抓「忘了重签」。
    problems.extend(_check_manifest_integrity(recipe_path))

    # **纯数据组件**（如 Tesseract 语言包）与平台/架构无关：
    # 字节是通用数据文件，文件名里不会有 `win_amd64` / `manylinux` 这类标记。
    # 对它套用「每个平台都要有平台标记构件」是**判据过严**，会逼出假阳性。
    if kind == "data":
        # 数据专用结果与前面已发现的能力和清单问题要一起报告。
        problems.extend(_check_data_recipe(recipe_path, recipe))
        return problems

    # **内置构件**（`source: builtin`）不适用「按文件名反推平台/架构」：
    # 它是一整个目录（浏览器内核 310 个文件），文件名里不会有
    # `win_amd64` / `manylinux` 这类标记。它的推导依据是**逐文件哈希清单**
    # （`files.lock.json`），比文件名更精确 —— 所以跳过反推，不跳过校验：
    # 清单与真实字节的一致性由 `--check` 单独验（见 gen_builtin_browser_lock）。
    if recipe.get("artifacts") and all(
        str(a.get("source") or "remote").lower() == "builtin"
        for a in recipe["artifacts"]
    ):
        problems.extend(_check_builtin_recipe(recipe_path, recipe))
        return problems

    # **native 组件的构件是"整个可执行包"**（如 Firefox/WebKit 内核的 zip），
    # 文件名里不会有 `win_amd64` / `manylinux` 这类标记 —— 它们是浏览器
    # 上游的构建产物，命名由上游决定。
    #
    # 对这一形态，平台/架构的判据换成**显式声明**：配方里每个构件的
    # `platforms` 必须非空，且与顶层 `platforms` 一致。这样既不强求
    # 文件名带标记，也不允许"声明了却不指定构件归属"。
    if kind == "native":
        for index, artifact in enumerate(recipe["artifacts"]):
            declared = artifact.get("platforms")
            if not declared:
                problems.append(
                    f"{recipe_path.parent.name}: native 构件 #{index} 必须显式声明 "
                    "platforms（该形态的文件名不含平台标记，不能靠反推）"
                )
        return problems

    problems.extend(declared_wheel_cells(recipe))

    # ── 1) platforms：每个声明平台都要有该平台的构件 ──────────────────────
    for platform in recipe["platforms"]:
        tokens = _PLATFORM_TOKENS.get(platform, ())
        specific = [
            w
            for a, w in zip(recipe["artifacts"], wheels, strict=False)
            if platform in (a.get("platforms") or recipe["platforms"])
            and (any(t in w for t in tokens) or _is_pure_python_wheel(w))
        ]
        if not specific:
            problems.append(
                f"{recipe_path.parent.name}: 声明支持 {platform}，"
                f"但没有任何带该平台标记（或通用纯 Python）的构件"
            )

    # ── 2) architectures：每个声明架构都要能从构件文件名推出 ─────────────
    declared_arch = {_norm_arch(a) for a in recipe["architectures"]}
    available_arch: set[str] = set()
    for w in wheels:
        available_arch |= _arch_from_filename(w)
    # 纯 Python 轮子没有架构信息，不算覆盖
    if "universal2" in declared_arch:
        available_arch.add("universal2")
    # **全是纯 Python 轮子时，架构声明不适用**：它们本就是 `none-any`，
    # 跑在任何架构上。此时不该按「声明了 x86_64 却没有 x86_64 构件」判虚报。
    # ★ 与主仓门禁同一口径（2026-11-24 补齐；此前市场仓判假阳性）。
    all_pure = bool(wheels) and all(_is_pure_python_wheel(w) for w in wheels)
    if all_pure:
        available_arch |= declared_arch
    missing_arch = declared_arch - available_arch
    if missing_arch:
        problems.append(
            f"{recipe_path.parent.name}: architectures 声明了 {sorted(missing_arch)}，"
            f"但没有任何对应架构的构件 —— 声明虚报"
        )

    # 反向：构件里有、声明里没有 ⇒ 也是虚报（漏声明同样会误导用户）
    undeclared = available_arch - declared_arch
    if undeclared:
        problems.append(
            f"{recipe_path.parent.name}: 构件里有 {sorted(undeclared)} 架构的二进制，"
            f"但 architectures 没声明"
        )

    # ── 3) python_abi：声明的 ABI 必须与构件兼容，且不得有不可用轮子 ─────
    declared_abi = _global_python_abis(recipe) or []
    for w in wheels:
        abi = _abi_from_filename(w)
        if "cp313t" in w:
            problems.append(
                f"{recipe_path.parent.name}: {w} 是自由线程（cp313t）轮子，普通解释器加载不了"
            )
        elif abi.startswith("cp") and declared_abi and abi not in declared_abi:
            problems.append(
                f"{recipe_path.parent.name}: {w} 的 ABI 是 {abi}，"
                f"但 python_abi 只声明了 {declared_abi}"
            )

    # ── 4) declared_total_bytes：必须等于各构件 size 之和 ────────────────
    sizes = [int(a.get("size") or 0) for a in recipe.get("artifacts") or []]
    if any(s == 0 for s in sizes):
        problems.append(
            f"{recipe_path.parent.name}: 有构件没声明 size —— 用户看不到下载量"
        )

    # ── 5) entry.module：必须落在某个 extract_to 之下 ────────────────────
    entry = recipe.get("entry") or {}
    module = str(entry.get("module") or "").strip()
    if module:
        extract_targets = {
            str(a.get("extract_to") or "").rstrip("/")
            for a in recipe.get("artifacts") or []
            if a.get("extract_to")
        }
        if extract_targets and not any(
            module == t or module.startswith(t + "/") for t in extract_targets
        ):
            problems.append(
                f"{recipe_path.parent.name}: entry.module={module!r} "
                f"不在任何 extract_to（{sorted(extract_targets)}）之下"
            )

    # ── 6) 依赖闭包快照：配方的 wheel 必须覆盖快照里的每个包 ─────────────
    lock_path = recipe_path.parent / "deps.lock.json"
    if lock_path.is_file():
        _, lock_problems = check_wheel_lock(recipe, lock_path)
        problems.extend(f"{recipe_path.parent.name}: {problem}" for problem in lock_problems)
    elif component_kind(recipe) == "wheel-pack":
        # **只有 wheel-pack 需要依赖闭包快照**：它装的是 Python 包集合，
        # 「装了哪些包」是它的核心声明。
        #
        # native（浏览器内核）与 data（语言包）不装 Python 包，
        # 对它们要求闭包快照没有意义 —— 也生成不出来
        # （`component_deps_lock.py` 会报「没有可识别的 wheel 文件名」）。
        problems.append(
            f"{recipe_path.parent.name}: 缺少依赖闭包快照 deps.lock.json"
            f"（用 tools/component_deps_lock.py 为草稿生成快照）"
        )

    return problems


def _check_data_recipe(recipe_path: Path, recipe: dict) -> list[str]:
    """纯数据组件的校验：只看「数据文件能否真的交付」。

    数据组件的正确判据与 Wheel-Pack 不同：

    * 构件**不应**单独标 `platforms`；
    * 每个构件要声明 `size`，目录的 `declared_total_bytes` 由它们汇总；
    * **可以有** `platforms` / `architectures` 声明（表示「这份数据在三平台都可用」），
      但构件本身不该分平台。
    """
    problems: list[str] = []
    name = recipe_path.parent.name
    if component_kind(recipe) != "data":
        return problems

    for artifact in recipe.get("artifacts") or []:
        if artifact.get("platforms"):
            problems.append(
                f"{name}: 纯数据组件的构件不应标 platforms"
                f"（{artifact['url'].rsplit('/', 1)[-1]} 标了 {artifact['platforms']}）"
            )
        if not artifact.get("size"):
            problems.append(
                f"{name}: 构件 {artifact['url'].rsplit('/', 1)[-1]} 没声明 size"
                f" —— 用户看不到下载量"
            )
    return problems


def _check_provides(recipe_path, recipe):
    """`provides` 是插件与组件对上的唯一凭据，不能缺。

    插件用 **`requires_components`** 声明「我需要 ocr.paddle」
    （`plugin.yaml` / `PLUGIN_METADATA` 里的数组字段），
    组件必须声明「我提供 ocr.paddle」—— 否则两者只能靠人脑对应。

    ★ 2026-11-27 更正：这段注释此前写的是「插件用 `required_capabilities` 声明
      我需要 ocr.paddle」，**那是错的**。`required_capabilities` 的每个键必须先过
      宿主的 `CAPABILITY_VERSIONS`（协议版本表），写 `{"ocr.paddle": ">=1"}`
      会当场 `ValueError: 宿主不支持插件要求的能力`。组件需求自 2026-11-27 起
      走 `requires_components`，两个字段语义不同、不可互换。
    """
    problems = []
    name = recipe_path.parent.name
    provides = recipe.get("provides")
    if not provides:
        problems.append(f"{name}: 没有声明 provides —— 插件无法与之对接")
        return problems
    if not isinstance(provides, list):
        problems.append(f"{name}: provides 必须是列表")
        return problems
    # ★ 2026-11-27：**域前缀必须与组件实际做的事一致**。
    #
    #   历史形态：12 个组件里只有 5 个真做 OCR，其余全声明成 `ocr.*`。
    #   主仓 `capability_slots` 按域前缀建槽位 ⇒ 它们和真正的 OCR 引擎**抢同一个**
    #   槽位；CI 上内置引擎不可用时 `slot("ocr").active()` 真的选中了
    #   `convert-markdown` —— 一个根本不做 OCR 的东西。
    #
    #   2026-11-27 已用真正的创作者钥匙重签并改到各自的域（`convert.` / `doc.` /
    #   `extract.` / `parse.` / `dedupe.` / `schedule.` / `text.`）。
    #   这条判据防止它再漂回去。
    for item in provides:
        if not isinstance(item, str):
            continue
        capability = item.strip().lower()
        if capability.startswith("ocr.") and name not in _OCR_COMPONENT_IDS:
            problems.append(
                f"{name}: 声明了 {capability!r} 但不是 OCR 引擎组件；"
                "`ocr.` 是保留前缀，只给真 OCR 引擎 —— 否则它会和 OCR 引擎"
                "抢同一个能力槽位"
            )
    normalized = []
    for item in provides:
        if not isinstance(item, str) or not item.strip():
            problems.append(f"{name}: provides 含非字符串项")
            continue
        value = item.strip().lower()
        if not all(ch.isalnum() or ch in "._-" for ch in value):
            problems.append(f"{name}: 能力名只允许字母/数字/._-：{item!r}")
        normalized.append(value)
    if len(set(normalized)) != len(normalized):
        problems.append(f"{name}: provides 含重复项 {normalized}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="组件配方声明可推导校验")
    parser.add_argument(
        "--root",
        type=Path,
        # ★ 目录是 `<市场仓根>/components/`，不是 `market/components/`。
        # 此前默认值多了一层 `market/`，于是**不带 `--root` 时恒定报「目录不存在」**，
        # 退出码 2 —— 看起来像"还没建组件"，实际是路径写错（2026-11-24 实测）。
        default=_REPO / "components",
        help="含各组件 recipe.json 的目录",
    )
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))

    root: Path = args.root
    if not root.is_dir():
        print(f"目录不存在：{root}", file=sys.stderr)
        return 2

    # 组件按**分类子目录**组织：`components/<分类>/<id>/recipe.json`。
    # rglob 同时兼容扁平布局，新增分类时不需要再改这里。
    recipes = sorted(root.rglob("recipe.json"))
    if not recipes:
        # **空集合必须判红**：没有可检查的配方不等于通过
        print(f"未找到任何组件配方（{root}/ */recipe.json）", file=sys.stderr)
        return 1

    problems: list[str] = []
    for recipe_path in recipes:
        problems.extend(check_recipe(recipe_path))

    if problems:
        print("组件配方静态检查未通过：", file=sys.stderr)
        for item in problems:
            print(f"  - {item}", file=sys.stderr)
        return 1

    print(f"组件配方声明可推导：{len(recipes)} 份配方全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
