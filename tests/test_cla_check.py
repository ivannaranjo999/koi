"""The `cla` check of pull requests (.github/workflows/cla.yml), run with a fake `gh`."""

import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "cla.yml"

# `contents/<path>` succeeds when the path is in $SIGNED; `pulls/<n>/files` prints $ADDED.
FAKE_GH = """#!/bin/sh
case "$*" in
  *"/contents/"*) for f in $SIGNED; do case "$*" in *"/contents/$f "*) exit 0 ;; esac; done; exit 1 ;;
  *"/files"*) printf '%s\\n' $ADDED ;;
  *) exit 2 ;;
esac
"""


def workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def check(tmp_path: Path, author: str, signed: str = "", added: str = "src/koi/cli.py") -> subprocess.CompletedProcess:
    gh = tmp_path / "gh"
    gh.write_text(FAKE_GH)
    gh.chmod(0o755)
    env = {"PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}", "REPO": "owner/koi", "OWNER": "owner",
           "AUTHOR": author, "NUMBER": "1", "BASE": "main", "SIGNED": signed, "ADDED": added}
    script = workflow()["jobs"]["cla"]["steps"][0]["run"]
    return subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True)


@pytest.mark.parametrize("author, signed, added, passes", [
    ("Newcomer", "", "src/koi/cli.py", False),
    ("Newcomer", "", "contributors/someone-else.md", False),
    ("Newcomer", "", "contributors/newcomer.md", True),
    ("Newcomer", "contributors/newcomer.md", "src/koi/cli.py", True),
    ("owner", "", "src/koi/cli.py", True),
])
def test_who_is_held_up(tmp_path, author, signed, added, passes):
    done = check(tmp_path, author, signed, added)
    assert (done.returncode == 0) is passes, done.stdout + done.stderr
    assert ("::error::" in done.stdout) is not passes


def test_no_code_of_a_pull_request_and_no_secrets():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "secrets." not in text
    assert all("uses" not in step for step in workflow()["jobs"]["cla"]["steps"])
    assert set(workflow()["permissions"].values()) == {"read"}


@pytest.mark.parametrize("name", ["README.md", "CONTRIBUTING.md", "CLA.md"])
def test_links_to_files_work(name):
    links = re.findall(r"\]\((?!https?:|#|\.\./\.\./)([^)#\s]+)", (ROOT / name).read_text(encoding="utf-8"))
    assert [link for link in links if not (ROOT / link).exists()] == []


def test_agreement_allows_other_licences():
    agreement = (ROOT / "CLA.md").read_text(encoding="utf-8")
    assert "under other licenses, including commercial licenses" in agreement
    assert "including commercial ones" in (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
