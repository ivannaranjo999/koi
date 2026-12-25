"""koi's own hand-written files stay within the default size limits (`code.max_file_lines`, `max_test_file_lines`).

That an oversize file is reported is covered by `tests/test_codesize.py`."""
from pathlib import Path

import pytest

from koi import codesize
from koi.config import CodeConfig

ROOT = Path(__file__).parents[1]


def test_no_file_of_koi_is_over_its_limit():
    if not (ROOT / ".git").exists():  # a directory, or a file in a worktree
        pytest.skip("not a git checkout: the size check lists files with git ls-files")
    over = [f"{path}: {lines} lines, limit {limit}" for path, lines, limit in codesize.over_limit(ROOT, CodeConfig())]
    assert over == [], "split these files into focused modules:\n" + "\n".join(over)
