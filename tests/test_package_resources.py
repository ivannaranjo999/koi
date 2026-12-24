"""The installed package must work without the git checkout: everything it needs ships inside src/koi."""

import fnmatch
import json
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "src" / "koi"

SCRIPT = r"""
import json, subprocess, sys
from pathlib import Path
import koi
from koi import dashboard, prompts
from koi.config import ROLES
from koi.runners import docker
from koi.web import server

res = {"file": koi.__file__}
res["agent_dockerfile"] = (docker.image_dir() / "Dockerfile").is_file()
res["roles"] = all(len(prompts.system_prompt(r)) > 100 for r in ROLES)
res["static"] = (server.STATIC / "index.html").is_file()
from koi import kai
res["kai"] = [kai.home.BRIEF.is_file(), (kai.docs_dir() / "settings.md").is_file()]

seen = {}
def fake_run(argv, **kw):
    ctx = Path(argv[-1])
    seen["dash"] = [(ctx / "Dockerfile").is_file(), (ctx / "koi" / "web" / "static" / "index.html").is_file()]
    return subprocess.CompletedProcess(argv, 0, "", "")
dashboard.subprocess.run = fake_run
dashboard.build("koi-dash:test")
res["dash"] = seen["dash"]

def fake_call(argv, **kw):
    ctx = Path(argv[-1])
    seen["agent"] = [(ctx / "Dockerfile").is_file(), any(a.startswith("koi.code=") for a in argv)]
    return 0
docker.subprocess.call = fake_call
docker.build_image("koi-agent:test")
res["agent"] = seen["agent"]
print(json.dumps(res))
"""


def test_package_works_from_a_copy(tmp_path):
    copy = tmp_path / "site" / "koi"
    shutil.copytree(PKG, copy, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    elsewhere = tmp_path / "cwd"
    elsewhere.mkdir()
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME")}
    env["PYTHONPATH"] = str(tmp_path / "site")
    p = subprocess.run([sys.executable, "-c", SCRIPT], cwd=elsewhere, env=env, capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    res = json.loads(p.stdout.strip().splitlines()[-1])
    assert res["file"].startswith(str(copy))  # really the copy, not the checkout
    assert res["agent_dockerfile"] and res["roles"] and res["static"]
    assert res["dash"] == [True, True]
    assert res["kai"] == [True, True]
    assert res["agent"] == [True, True]


def _covered(rel: str, globs: list[str]) -> bool:
    parts = rel.split("/")
    for g in globs:
        gparts = g.split("/")
        if len(gparts) == len(parts) and all(fnmatch.fnmatchcase(a, b) for a, b in zip(parts, gparts)):
            return True
    return False


def test_package_data_covers_every_resource():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text())
    globs = data["tool"]["setuptools"]["package-data"]["koi"]
    missing = [str(p.relative_to(PKG)) for p in PKG.rglob("*")
               if p.is_file() and p.suffix not in (".py", ".pyc") and "__pycache__" not in p.parts
               and not _covered(p.relative_to(PKG).as_posix(), globs)]
    assert missing == []


def test_packaged_docs_are_the_repository_docs():
    docs = PKG / "docs"
    assert docs.resolve() == ROOT / "docs"  # one source of truth
    globs = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["setuptools"]["package-data"]["koi"]
    # rglob does not follow the link, so the test above does not see the docs
    # docs/design/ holds mockups for people who work on koi; it is not shipped.
    missing = [p.name for p in docs.iterdir() if p.name != "design" and not _covered(f"docs/{p.name}", globs)]
    assert missing == []
