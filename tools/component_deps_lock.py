"""依赖闭包快照：把「网上的事实」固化成仓内文件。

## 为什么需要这个工具

组件的 `recipe.json` 手写列出每个 wheel。而一个包的真实依赖闭包要联网查 PyPI 才
知道 —— 手写必然漏（v1.0.23→v1.0.27 连续 5 轮都在补漏掉的包：paddlex、colorlog、
urllib3、annotated-types …）。

**但本地不该联网**（维护者的开发机，且 105 个 wheel 约 320 MB 不能本地拉）。
所以把两边拆开：

* **本工具（联网、慢）**：算一次闭包，写进 `deps.lock.json` 入库。
  由 CI 定期跑或人工触发，**不在 static 门禁里**。
* **门禁（零网络、毫秒级）**：读快照 + 读配方，只做集合包含判定。

## 用法

```bash
# 算一份快照（需要联网）。--recipe 指向组件配方
python tools/component_deps_lock.py --recipe "/path/to/my-component/recipe.json"

# 校验快照与配方一致（零网络，门禁用这个）
python tools/component_deps_lock.py --recipe "/path/to/my-component/recipe.json" --check
```

## 判据（--check 模式）

1. 快照里列出的**每个包**，配方里都必须有对应 wheel 文件名；
2. 快照必须声明它对应的 `recipe_digest` —— 配方变了而快照没重算，**判红**；
3. 已声明的直接必需包（`requires`）不得从快照中消失；同一 wheel 文件名的镜像
   必须声明相同 SHA-256。不同版本/构建/平台文件名不视为同一构件。

这里只校验声明，不检查未选 extras、版本约束、实际下载内容、平台安装或宿主权限。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from pathlib import Path
from urllib.parse import unquote, urlsplit

if __package__:
    from . import check_component_recipes as recipe_checks
else:
    import check_component_recipes as recipe_checks

_normalize = recipe_checks.normalize_distribution

#: 环境标记评估口径（CI 与本机都按 linux/cp313 算；只影响条件依赖的取舍）。
_ENV = {"python_version": "3.13", "sys_platform": "linux", "platform_system": "Linux"}

#: 不需要单独装的标准库/特殊项。
_BUILTIN = {"argparse", "typing", "dataclasses"}


def _marker_ok(marker: str, platform: str = "windows") -> bool:
    """判断 PEP 508 环境标记在当前目标平台上是否成立。

    **早先这里只判断 `python_version`**，遇到 `platform_system == "Linux"`
    就直接返回 True —— 于是 `torch` 的 CUDA 依赖
    （`nvidia-cublas` / `triton` / `cuda-toolkit` 等，全是 Linux 专用）
    被算进了 Windows 的闭包，配方里却没有它们，门禁报「配方缺少闭包声明的包」。

    这是「快照与配方不同源」的典型：两边对同一个标记给出不同结论。
    现在两边用同一套求值规则（与 `gen_component_recipe.py` 一致）。
    """
    marker = (marker or "").strip()
    if not marker:
        return True
    lowered = marker.lower()
    if "extra" in lowered:
        return False

    target_system = {"windows": "Windows", "linux": "Linux", "macos": "Darwin"}[platform]
    facts = {
        "platform_system": target_system,
        "python_version": _ENV["python_version"],
        "sys_platform": {"windows": "win32", "linux": "linux", "macos": "darwin"}[platform],
        "os_name": "nt" if platform == "windows" else "posix",
    }
    pattern = re.compile(r"(\w+)\s*(>=|<=|==|!=|<|>)\s*[\"']([^\"']+)[\"']")

    def _eval_one(expr: str) -> bool:
        match = pattern.search(expr)
        if not match:
            return True
        key, operator, expected = match.groups()
        actual = facts.get(key)
        if actual is None:
            return True
        if key == "python_version":
            try:
                have_t = tuple(int(x) for x in actual.split("."))
                want_t = tuple(int(x) for x in expected.split("."))
            except ValueError:
                return True
            return {
                ">=": have_t >= want_t,
                "<=": have_t <= want_t,
                "==": have_t == want_t,
                "!=": have_t != want_t,
                "<": have_t < want_t,
                ">": have_t > want_t,
            }[operator]
        equal = actual.strip().lower() == expected.strip().lower()
        return equal if operator == "==" else (not equal if operator == "!=" else True)

    for disjunct in re.split(r"\bor\b", lowered):
        if all(_eval_one(part) for part in re.split(r"\band\b", disjunct)):
            return True
    return False


def _dep_names(requires: list[str] | None) -> list[str]:
    """从 requires_dist 抽出本口径下需要的包名。"""
    out: list[str] = []
    for raw in requires or []:
        if "extra ==" in raw:
            continue
        head, _, marker = raw.partition(";")
        if not _marker_ok(marker):
            continue
        name = re.split(r"[<>=!\[(]", head.strip(), maxsplit=1)[0].strip()
        # 排除 GPU/CUDA 运行时：与 gen_component_recipe.py 同一条纪律。
        # Linux 上 torch 默认拉整套 CUDA（约 2.3 GiB），而本项目 OCR 是纯 CPU。
        if _normalize(name).startswith(("nvidia-", "cuda-", "triton", "pytorch-triton")):
            continue
        if name and _normalize(name) not in _BUILTIN:
            out.append(name)
    return out


def compute_closure(seed_packages: list[str]) -> dict[str, list[str]]:
    """递归展开闭包，返回 `{包名: 它的直接依赖}`（已规范化）。"""
    edges: dict[str, list[str]] = {}
    queue = list(seed_packages)
    while queue:
        name = queue.pop()
        key = _normalize(name)
        if key in edges:
            continue
        try:
            with urllib.request.urlopen(
                f"https://pypi.org/pypi/{name}/json", timeout=30
            ) as response:
                data = json.load(response)
        except Exception:  # noqa: BLE001 - 查不到就记空，不中断整轮
            edges[key] = []
            continue
        deps = _dep_names(data["info"].get("requires_dist"))
        edges[key] = [_normalize(d) for d in deps]
        for dep in deps:
            if _normalize(dep) not in edges:
                queue.append(dep)
    return edges


def _required_distributions(recipe: dict) -> set[str]:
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
    normalized = {_normalize(name.strip()) for name in value}
    if len(normalized) != len(value):
        raise ValueError("requires 含重复发行包名")
    return normalized


def _wheel_identity_problems(recipe: dict, lock_path: Path) -> list[str]:
    """Extend the author's check without changing signed data or the legacy recipe gate."""
    try:
        requirements = _required_distributions(recipe)
    except ValueError as error:
        return [str(error)]
    try:
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
        packages = lock.get("packages") if isinstance(lock, dict) else None
        if (not isinstance(packages, list) or not packages
                or not all(isinstance(name, str) for name in packages)
                or lock.get("recipe_digest") != recipe_checks._recipe_digest(recipe)):
            raise ValueError("快照结构或配方摘要不符")
    except (OSError, ValueError) as error:
        return [f"{lock_path.name} 无法复核：{error}"]
    missing = sorted(requirements - {_normalize(name) for name in packages})
    problems = [f"{lock_path.name} 缺少 requires 直接必需包 {missing}"] if missing else []
    digests: dict[str, set[str]] = {}
    for artifact in recipe["artifacts"]:
        if artifact.get("format") not in (None, "whl"):
            continue
        try:
            basename = unquote(urlsplit(str(artifact.get("url") or "")).path.rsplit("/", 1)[-1])
        except ValueError:
            continue  # The existing wheel-name check treats invalid URL syntax as no evidence.
        if recipe_checks._WHEEL_BASENAME.fullmatch(basename):
            digest = artifact.get("sha256")
            if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
                problems.append(f"配方 wheel 的 sha256 声明无效：{basename}")
                continue
            digests.setdefault(basename.lower(), set()).add(digest.lower())
    for name, variants in sorted(digests.items()):
        if len(variants) > 1:
            problems.append(f"配方同名 wheel 的 sha256 声明不一致：{name}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="组件依赖闭包快照")
    parser.add_argument("--recipe", required=True, type=Path)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--check", action="store_true", help="只校验，不联网")
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))

    recipe_path: Path = args.recipe
    if not recipe_path.is_file():
        print(f"配方不存在：{recipe_path}", file=sys.stderr)
        return 2
    # 市场仓是独立 checkout，不依赖主仓 `omnicrawler` 包：
    # 用内联的结构校验与摘要（与主仓同算法）。
    recipe = recipe_checks.load_recipe(recipe_path)
    out_path = args.out or recipe_path.parent / "deps.lock.json"

    if args.check:
        if not out_path.is_file():
            print(f"缺少依赖闭包快照：{out_path}", file=sys.stderr)
            return 1
        count, problems = recipe_checks.check_wheel_lock(recipe, out_path)
        if not problems:
            problems = _wheel_identity_problems(recipe, out_path)
        if problems:
            for problem in problems:
                print(problem, file=sys.stderr)
            return 1
        print(f"依赖快照已核对：{count} 个包均有对应的 wheel 文件名（未下载、未安装）")
        return 0

    # 算闭包：种子 = 配方里 wheel 名对应的包（去掉版本与标签）
    seeds: list[str] = []
    for artifact in recipe.get("artifacts") or []:
        filename = str(artifact.get("url") or "").rsplit("/", 1)[-1]
        if not filename.endswith((".whl", ".tar.gz")):
            continue
        seeds.append(filename.split("-")[0])
    if not seeds:
        print("配方里没有可识别的 wheel 文件名，无法算闭包", file=sys.stderr)
        return 2

    edges = compute_closure(seeds)
    closure = sorted({pkg for deps in edges.values() for pkg in deps} | set(edges))
    snapshot = {
        "_comment": "依赖闭包快照（工具生成，勿手改）：改配方后请重新运行 component_deps_lock.py",
        "recipe_digest": recipe_checks._recipe_digest(recipe),
        "python_version": _ENV["python_version"],
        "packages": closure,
    }
    # ★ `newline="\n"` 必需：Windows 上默认会把 `\n` 写成 `\r\n`，
    #   而 `deps.lock.json` 的字节进了 `package.manifest.json` 的 sha256 清单。
    #   实测后果：本地（CRLF）算的哈希与 CI（git 按 eol=lf 检出成 LF）不一致，
    #   表现为「本地绿、CI 红：清单与文件不一致」。
    out_path.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"已写入 {out_path}：{len(closure)} 个包")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
