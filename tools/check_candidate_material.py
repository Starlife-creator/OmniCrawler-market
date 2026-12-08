#!/usr/bin/env python3
"""Static staging checks only; never executes candidate code or publishes it."""
from __future__ import annotations

import argparse
import ast
import json
from pathlib import Path

import yaml


def check(root: Path) -> list[str]:
    """Keep staged candidates as unsigned source and lightweight fixtures."""
    problems = []
    if root.is_symlink():
        return [f"{root.name}: symbolic staging root"]
    for path in sorted(root.rglob("*")):
        label = path.relative_to(root).as_posix()
        if path.is_symlink():
            problems.append(f"{label}: symbolic link")
            continue
        if path.is_dir():
            continue
        if not path.is_file():
            problems.append(f"{label}: not a regular file")
            continue
        suffix = path.suffix.lower()
        if suffix in {".sig", ".asc", ".key", ".pem", ".zip", ".gz", ".whl", ".exe", ".dll", ".ocp"}:
            problems.append(f"{label}: signature, key or built package does not belong in source staging")
            continue
        if suffix not in {".py", ".yaml", ".yml", ".json"}:
            continue
        try:
            source = path.read_text(encoding="utf-8")
            if suffix == ".py":
                ast.parse(source, filename=label)
            elif suffix == ".json":
                json.loads(source)
            else:
                yaml.safe_load(source)
        except (OSError, ValueError, SyntaxError, yaml.YAMLError) as exc:
            problems.append(f"{label}: {type(exc).__name__}: {exc}")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("candidates"))
    args = parser.parse_args()
    problems = check(args.root)
    if problems:
        print("\n".join(problems))
        return 1
    print("OK: unsigned candidate source syntax; no runtime, signing or publishing claim")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
