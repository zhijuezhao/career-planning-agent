"""依赖漂移闸门（#29，2026-10-22）。

## 为什么要一条**测试**来守依赖

之前的三方不一致（源码声明 langgraph<0.3 / 本机跑 1.2.11 / Dockerfile 裸包名现解析）
让"本机能跑"变成废话：CI 和容器装到的可能是完全不同的版本组合，
而**没有任何东西会报错** —— 直到某天线上行为对不上才发现。

这条用例把"声明"和"实际"钉在一起，不需要网络：

1. `requirements.lock.txt` 里每个 `==` 版本，**必须**正是当前环境装着的版本；
2. `pyproject.toml` 的版本区间，**必须**允许锁文件里的那个版本。

任何一侧漂了，这里立刻红 —— 而不是等到容器里 500 才发现。
"""

from __future__ import annotations

import pathlib
import re
from importlib.metadata import PackageNotFoundError, version

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[3]
LOCK_FILE = ROOT / "requirements.lock.txt"
PYPROJECT = ROOT / "pyproject.toml"

#: `包名==版本`（允许 extras：[standard]），忽略注释与空行
_LOCK_LINE = re.compile(r"^\s*(?P<name>[A-Za-z0-9._-]+)(?:\[[^\]]*\])?\s*==\s*(?P<ver>[^\s#]+)")


def _locked_pins() -> dict[str, str]:
    pins: dict[str, str] = {}
    for line in LOCK_FILE.read_text(encoding="utf-8").splitlines():
        match = _LOCK_LINE.match(line)
        if match:
            pins[match.group("name")] = match.group("ver")
    return pins


def test_lock_file_exists_and_is_not_empty():
    assert LOCK_FILE.is_file(), "requirements.lock.txt 不见了（CI/Docker 都靠它安装）"
    assert len(_locked_pins()) >= 20, "锁文件条目少得可疑，检查是不是被截断了"


def test_locked_versions_are_actually_installed():
    """锁文件说的版本 == 当前环境实际装的版本。"""
    mismatches: list[str] = []
    for name, expected in _locked_pins().items():
        try:
            installed = version(name)
        except PackageNotFoundError:
            mismatches.append(f"{name}: 已声明 {expected}，但环境里**没装**")
            continue
        if installed != expected:
            mismatches.append(f"{name}: 锁定 {expected}，实际 {installed}")
    assert mismatches == [], "依赖漂移：\n  " + "\n  ".join(mismatches)


def test_pyproject_ranges_admit_locked_versions():
    """`pyproject.toml` 的区间必须允许锁文件里的版本（否则 `pip install -e .` 会打架）。"""
    from packaging.requirements import Requirement

    text = PYPROJECT.read_text(encoding="utf-8")
    # 只看 [tool.poetry.dependencies] 段
    block = text.split("[tool.poetry.dependencies]", 1)[1].split("\n[", 1)[0]

    declared: dict[str, str] = {}
    for raw in block.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip().strip('"')
        value = value.strip()
        # 形如 {extras = [...], version = ">=1.2,<2"}
        version_part = re.search(r'version\s*=\s*"([^"]+)"', value)
        declared[key.lower()] = version_part.group(1) if version_part else value.strip('"')

    pins = _locked_pins()
    problems: list[str] = []
    for name, pinned in pins.items():
        spec = declared.get(name.lower())
        if spec is None:
            # 允许锁文件里有 pyproject 没声明的（例如纯测试工具），但不该反过来
            continue
        requirement = Requirement(f"{name}{spec}")
        if pinned not in requirement.specifier:
            problems.append(f"{name}: pyproject 要求 {spec}，锁文件给的是 {pinned}")

    assert problems == [], "声明与实际不一致：\n  " + "\n  ".join(problems)


@pytest.mark.parametrize("name", ["langgraph", "langchain-core", "langchain-openai"])
def test_langchain_family_is_not_pinned_to_the_old_majors(name: str):
    """回归：#29 之前声明 `langgraph<0.3` / `langchain<0.4`，但实装与回归都在 1.x。

    这三条钉住"别再退回旧 major"，否则 CI 会装回 0.2/0.3 那套，和本机彻底分叉。
    """
    from packaging.requirements import Requirement

    text = PYPROJECT.read_text(encoding="utf-8")
    block = text.split("[tool.poetry.dependencies]", 1)[1].split("\n[", 1)[0]
    match = re.search(rf'^"?{re.escape(name)}"?\s*=\s*(.+)$', block, re.MULTILINE)
    assert match, f"pyproject 里找不到 {name} 的声明"

    value = match.group(1).strip()
    version_part = re.search(r'version\s*=\s*"([^"]+)"', value)
    spec = version_part.group(1) if version_part else value.strip('"')

    requirement = Requirement(f"{name}{spec}")
    installed_major = version(name).split(".")[0]
    assert f"{installed_major}.0" in requirement.specifier or any(
        version(name) in requirement.specifier for _ in [0]
    ), f"{name}{spec} 不接受实际安装的 {version(name)}"
