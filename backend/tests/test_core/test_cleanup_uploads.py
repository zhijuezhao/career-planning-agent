"""上传目录清理的纯函数测试（审计 I，2026-10-26）。"""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path
from uuid import uuid4

import pytest
from scripts.cleanup_uploads import find_orphan_files, prune_empty_user_dirs

#: 为什么不用 pytest 的 `tmp_path` / `tempfile.mkdtemp`：本机沙箱下这些目录创建后
#: 不可再写入（WinError 5；`test_pdf_extractor` 等老用例同样受影响），与被测逻辑无关。
#: 这里用 `os.makedirs` 在仓库内建一次性目录（名字带 uuid，互不干扰），测完自己删。
_TEST_TMP_PARENT = Path(__file__).resolve().parents[2]


@pytest.fixture
def upload_root():
    base = _TEST_TMP_PARENT / f"_cleanup_test_{uuid4().hex}"
    root = base / "uploads"
    (root / "user_1").mkdir(parents=True)
    yield root
    shutil.rmtree(base, ignore_errors=True)


def _make_file(path, age_days: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    old = time.time() - age_days * 86400
    os.utime(path, (old, old))


def test_deletes_only_old_unreferenced(upload_root):
    old_orphan = upload_root / "user_1" / "old.pdf"
    new_orphan = upload_root / "user_1" / "new.pdf"
    old_referenced = upload_root / "user_1" / "kept.pdf"
    _make_file(old_orphan, 40)
    _make_file(new_orphan, 1)
    _make_file(old_referenced, 90)

    orphans = find_orphan_files(upload_root, {old_referenced.resolve()}, older_than_days=30)

    assert orphans == [old_orphan]


def test_never_deletes_referenced_even_if_ancient(upload_root):
    referenced = upload_root / "user_1" / "ancient.pdf"
    _make_file(referenced, 3650)
    assert find_orphan_files(upload_root, {referenced.resolve()}, older_than_days=30) == []


def test_missing_root_is_noop(upload_root):
    assert find_orphan_files(upload_root / "nope", set(), older_than_days=30) == []


def test_negative_days_rejected(upload_root):
    with pytest.raises(ValueError):
        find_orphan_files(upload_root, set(), older_than_days=-1)


def test_import_dir_is_never_touched(upload_root):
    """`uploads/import/` 是导入原始表格（库里只存 file_name）→ 清理绝不能碰。"""
    imported = upload_root / "import" / "old_table.xlsx"
    _make_file(imported, 400)

    assert find_orphan_files(upload_root, set(), older_than_days=30) == []


def test_prune_only_removes_empty_user_dirs(upload_root):
    empty = upload_root / "user_2"
    kept = upload_root / "user_3"
    empty.mkdir(parents=True)
    _make_file(kept / "a.pdf", 1)

    # fixture 自带的 `user_1` 也是空的 —— 一并删掉
    assert prune_empty_user_dirs(upload_root) == 2
    assert not empty.exists()
    assert not (upload_root / "user_1").exists()
    assert kept.exists()
