"""P1-5 市场仓侧 semver 口径统一：解析、区间、兼容判定与边界导出负样例。"""
from __future__ import annotations

from itertools import pairwise, permutations

import pytest
from catalog_lib.core_version import (
    CoreRange,
    SemVer,
    compatible_core_bounds,
    core_version_satisfies,
    parse_compatible_core,
)


# --- 解析 --------------------------------------------------------------------
@pytest.mark.parametrize(
    "text",
    ["0.11.2", "1.0.0", "2.3.4-rc.1", "10.20.30"],
)
def test_semver_parse_valid(text: str) -> None:
    version = SemVer.parse(text)
    assert str(version) == text


@pytest.mark.parametrize("bad", ["1", "1.2", "v1.2.3", "1.2.x", "latest", ""])
def test_semver_parse_invalid(bad: str) -> None:
    with pytest.raises(ValueError):
        SemVer.parse(bad)


# --- 区间解析与兼容判定 --------------------------------------------------------
def test_gte_lower_bound_accepted() -> None:
    assert core_version_satisfies(">=0.11.2", "0.11.2")
    assert core_version_satisfies(">=0.11.2", "1.0.0")
    assert not core_version_satisfies(">=0.11.2", "0.11.1")


def test_exclusive_upper_bound_rejected() -> None:
    assert core_version_satisfies(">=1.2.0,<2.0.0", "1.9.9")
    assert not core_version_satisfies(">=1.2.0,<2.0.0", "2.0.0")


def test_inclusive_upper_bound_accepted() -> None:
    assert core_version_satisfies(">=1.2.0,<=1.2.3", "1.2.3")
    assert not core_version_satisfies(">=1.2.0,<=1.2.3", "1.2.4")


def test_caret_range_semantics() -> None:
    assert core_version_satisfies("^1.2.3", "1.2.3")
    assert core_version_satisfies("^1.2.3", "1.9.9")
    assert not core_version_satisfies("^1.2.3", "2.0.0")
    # 0.x 版本 caret 收紧到 minor
    assert core_version_satisfies("^0.2.3", "0.2.9")
    assert not core_version_satisfies("^0.2.3", "0.3.0")


def test_tilde_range_semantics() -> None:
    assert core_version_satisfies("~1.2.3", "1.2.9")
    assert not core_version_satisfies("~1.2.3", "1.3.0")


def test_exact_version_range() -> None:
    assert core_version_satisfies("==1.2.3", "1.2.3")
    assert not core_version_satisfies("==1.2.3", "1.2.4")
    assert core_version_satisfies("1.2.3", "1.2.3")


@pytest.mark.parametrize(
    "bad",
    ["latest", ">=foo", "1.2.x", "^abc", ">=2.0.0,<1.0.0", ">=1.0.0,<=0.9.0"],
)
def test_compatible_core_invalid_format_rejected(bad: str) -> None:
    with pytest.raises(ValueError):
        parse_compatible_core(bad)


def test_bounds_exported() -> None:
    assert compatible_core_bounds(">=0.11.2") == ("0.11.2", None)
    assert compatible_core_bounds(">=1.2.0,<2.0.0") == ("1.2.0", "2.0.0")
    assert compatible_core_bounds("==1.2.3") == ("1.2.3", "1.2.3")


def test_range_contains_ordering() -> None:
    range_ = CoreRange(lower=SemVer.parse("1.2.0"), upper=SemVer.parse("2.0.0"))
    assert range_.contains(SemVer.parse("1.2.0"))
    assert not range_.contains(SemVer.parse("0.9.0"))


@pytest.mark.parametrize("clauses", [
    (">1.3.0", "<=1.3.0"),
    (">=2.0.0", "^1.5.0"),
    (">=1.3.0", "~1.2.0"),
    ("<=1.3.0", "==1.3.0", "<1.3.0"),
])
def test_empty_intersection_is_rejected_in_every_clause_order(clauses: tuple[str, ...]) -> None:
    for order in permutations(clauses):
        with pytest.raises(ValueError, match="没有满足全部条件的版本"):
            parse_compatible_core(",".join(order))


@pytest.mark.parametrize(("clauses", "accepted", "rejected"), [
    ((">=1.2.3", ">1.2.3", "~1.2.0"), "1.2.4", ("1.2.3", "1.3.0")),
    (("^1.2.3", "<=1.4.0", "<1.4.0"), "1.3.9", ("1.2.2", "1.4.0")),
    ((">=1.3.0", "1.3.0", "<=1.3.0"), "1.3.0", ("1.3.0-rc.1", "1.3.1")),
    ((">=1.3.0-rc.2", "<1.3.0"), "1.3.0-rc.10", ("1.3.0-rc.1", "1.3.0")),
])
def test_each_clause_remains_in_force_in_every_order(
    clauses: tuple[str, ...], accepted: str, rejected: tuple[str, ...],
) -> None:
    for order in permutations(clauses):
        declared = ",".join(order)
        assert core_version_satisfies(declared, accepted)
        assert not any(core_version_satisfies(declared, version) for version in rejected)


def test_prerelease_precedence_is_not_raw_string_order() -> None:
    ordered = [SemVer.parse("1.0.0" + suffix) for suffix in (
        "-alpha", "-alpha.1", "-alpha.2", "-alpha.10", "-alpha.beta", "-beta", "-rc.1", "",
    )]
    assert all(before < after for before, after in pairwise(ordered))
    assert not core_version_satisfies(">=1.0.0", "1.0.0-rc.1")


@pytest.mark.parametrize("declared", [
    "<0.0.0-0", ">1.0.0-rc.1,<1.0.0-rc.1.0", ">1.0.0,<1.0.1-0",
])
def test_open_interval_with_no_admissible_semver_is_empty(declared: str) -> None:
    with pytest.raises(ValueError, match="没有满足全部条件的版本"):
        parse_compatible_core(declared)


@pytest.mark.parametrize("malformed", [
    ">=1.0.0,", ",>=1.0.0", ">=1.0.0,,<2.0.0", ">= 1.2.3", "1.2.3-rc..1", ">=1.2.3-rc.01", "01.2.3",
])
def test_malformed_range_is_not_a_compatibility_claim(malformed: str) -> None:
    with pytest.raises(ValueError):
        parse_compatible_core(malformed)
