"""What the removed `code.max_test_file_lines` meant: a test file now gets a multiple of `code.max_file_lines`.

Pure. Temporary, like `removed_settings`, which is the only caller."""

from __future__ import annotations

from typing import Any

from koi import fixed_values
from koi.config_sections import CodeConfig


def _max_file_lines(*layers: Any) -> int:
    """`code.max_file_lines` in force: of the first layer (a file's settings) that sets a number, else the default."""
    for data in layers:
        code = data.get("code") if isinstance(data, dict) else None
        value = code.get("max_file_lines") if isinstance(code, dict) else None
        if isinstance(value, int):
            return max(0, value)
    return CodeConfig.max_file_lines


def test_lines(old: Any, data: Any, above: Any) -> str:
    """The sentence that names the old and the new limit of test files; "" when they are the same. The old one cannot
    be carried over: no setting holds a limit of its own for test files."""
    limit = _max_file_lines(data, above)
    now = fixed_values.test_file_lines(limit)
    if old is None or old == now:
        return ""
    said = f"twice code.max_file_lines ({limit}): {now}" if limit else "without a limit, like code.max_file_lines (0)"
    return f"code.max_test_file_lines was {old}, test files are now {said}"
