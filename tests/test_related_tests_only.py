"""Tests do not wait for the disk, and no default text asks an agent for the whole test suite."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import koi
from koi import autoideas, prompts
from koi.store import Store

SRC = Path(koi.__file__).resolve().parent


def test_a_store_in_tests_does_not_wait_for_the_disk(tmp_path):
    assert Store(tmp_path / "koi.db").db.execute("PRAGMA synchronous").fetchone()[0] == 0  # OFF


def test_koi_itself_keeps_the_safe_default(tmp_path):
    code = ("import sys; from pathlib import Path; from koi.store import Store; "
            "print(Store(Path(sys.argv[1])).db.execute('PRAGMA synchronous').fetchone()[0])")
    env = {**os.environ, "PYTHONPATH": str(SRC.parent)}  # a separate program: tests/conftest.py is not loaded
    out = subprocess.run([sys.executable, "-c", code, str(tmp_path / "koi.db")], env=env, check=True,
                         capture_output=True, text=True).stdout.strip()
    assert out == "2"  # FULL
    assert not [p for p in SRC.rglob("*.py") if "synchronous" in p.read_text().lower()]


def test_roles_that_change_code_ask_for_related_tests_only():
    for role in ("builder", "uiux"):
        text = prompts.system_prompt(role)
        assert "Run only the tests related to your change" in text
        assert "koi runs the full suite itself when it merges" in text
        assert "A project without one has no such run" in text
        assert "Run the project's tests" not in text and "re-run the tests" not in text


def test_tickets_koi_files_ask_for_related_tests():
    body = autoideas.body_of(autoideas.Finding(source="sweep", key="k", title="Fix it"), "why")
    assert "related tests pass; koi runs the full suite at the merge" in body
    assert "full test suite passes" not in body
