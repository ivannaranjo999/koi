"""The TOOLS row of a failed agent tool update in `koi todo` and `koi status` (T-434)."""
from __future__ import annotations

import pytest

from koi import config, ops, paths, tool_update
from koi.board import Board
from koi.store import Store
from tests.test_deploy_cli import koi, proj  # noqa: F401


@pytest.fixture
def failed(proj):  # noqa: F811
    path = paths.project_config("p")
    path.write_text(path.read_text().replace("kind: local", "kind: docker"))
    tool_update._record(proj, {"claude": "2.1.400"}, "claude 2.1.355 -> 2.1.400: the build failed: boom")
    return config.load("p")


def test_todo_status_show_done(failed, capsys):
    assert koi("todo") == 0
    out = capsys.readouterr().out
    assert "TOOLS" in out and "agent tools were not updated" in out
    assert koi("status") == 0
    out = capsys.readouterr().out
    assert "NEEDS YOU" in out and "koi job run tool_update" in out and "1 (koi todo)" in out
    store, board = Store(failed.db_path), Board.for_config(failed)
    assert "TOOLS update [blocks nothing: no ticket waits for it] agent tools were not updated" in ops.status_text(failed, store, board, False)
    assert koi("todo", "show", "TOOLS", "update") == 0
    assert "2.1.400" in capsys.readouterr().out
    assert koi("todo", "apply", "TOOLS", "update") == 1
    assert koi("todo", "done", "TOOLS", "nope") == 1
    assert koi("todo", "done", "TOOLS", "update") == 0
    assert koi("todo", "done", "TOOLS", "update") == 1
    capsys.readouterr()
    koi("todo")
    assert "TOOLS" not in capsys.readouterr().out
