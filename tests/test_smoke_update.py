"""Before a self-update restart the supervisor runs the NEW code read-only against the real ~/.koi (`koi smoke`).

Incident 2026-12-09: a merged layout change made koi see zero projects (data still in the old layout) and
deadlock. The restart must only happen when every project the running koi loaded still loads.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from koi import cli, config as config_mod, ops, projects, supervisor
from conftest import git

SRC = Path(__file__).resolve().parents[1] / "src"


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "koihome"
    monkeypatch.setenv("KOI_HOME", str(h))
    # the real `python -m koi smoke` subprocess must import this checkout's code
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(filter(None, [str(SRC), os.environ.get("PYTHONPATH")])))
    (h / "config").mkdir(parents=True)
    (h / "config" / "koi.yaml").write_text("defaults:\n  billing: {max_parallel: 2}\ndashboard: false\n")
    return h


class FakeEngine:
    def __init__(self, repo: Path | None = None, secrets: dict | None = None):
        self.self_updated = True
        self.notes: list[tuple[str, dict]] = []
        self.cfg = SimpleNamespace(repo=repo, secrets=secrets or {})

    def notify(self, msg, **kw):
        self.notes.append((msg, kw))


def sup_with(names, smoke_fn=None, repo=None, secrets=None) -> supervisor.Supervisor:
    sup = supervisor.Supervisor(gcfg=config_mod.GlobalConfig(), update_fn=lambda **kw: 0, smoke_fn=smoke_fn)
    sup.engines = {n: FakeEngine(repo, secrets) for n in names}
    return sup


def proc(stdout="", rc=0, stderr=""):
    return lambda: subprocess.CompletedProcess([], rc, stdout, stderr)


def ok_for(*names):
    return proc(json.dumps({"projects": {n: "ok" for n in names}}))


def notes(sup) -> list[tuple[str, dict]]:
    return [n for e in sup.engines.values() for n in e.notes]


def make_repo(tmp_path: Path, name: str) -> Path:
    r = tmp_path / "repos" / name
    r.mkdir(parents=True)
    git("init", "-q", "-b", "main", cwd=r)
    (r / "README.md").write_text(name)
    git("add", ".", cwd=r)
    git("commit", "-q", "-m", "init", cwd=r)
    return r


def old_layout(home: Path, repo: Path, name: str = "alpha") -> None:
    """Data as an older koi kept it: ~/.koi/<project>/koi.yaml and board/ (no config/projects/)."""
    d = home / name
    (d / "board").mkdir(parents=True)
    (d / "koi.yaml").write_text(f"project:\n  name: {name}\n  repo: {repo}\n")
    (d / "board" / "T-001-idea.md").write_text("---\nid: T-001\ntitle: idea\nstatus: backlog\n---\n")


def snapshot(root: Path) -> dict[str, tuple]:
    out = {}
    for p in sorted(root.rglob("*")):
        st = p.stat()
        content = hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "dir"
        out[str(p.relative_to(root))] = (content, st.st_mtime_ns, st.st_mode)
    return out


# ------------------------------------------------------------------ the probe
def test_old_layout_data_fails_the_smoke_test_and_keeps_old_code(home, tmp_path):
    """The running koi loaded `alpha`; the new code only reads the new layout and finds zero projects."""
    old_layout(home, make_repo(tmp_path, "alpha"))
    sup = sup_with(["alpha"])  # default smoke_fn: real `python -m koi smoke` subprocess
    ok, reason = sup.smoke_check()
    assert not ok and "alpha: not found" in reason
    sup.engines["alpha"].self_updated = True
    sup.maybe_restart()
    assert not sup.restart_requested
    [(msg, kw)] = notes(sup)
    assert kw["kind"] == "error" and "keeps running the old version" in msg and "alpha: not found" in msg


def test_matching_layout_passes_and_restarts(home, tmp_path):
    projects.init_project(make_repo(tmp_path, "alpha"), "alpha")
    sup = sup_with(["alpha"])
    assert sup.smoke_check() == (True, "")
    sup.maybe_restart()
    assert sup.restart_requested
    assert notes(sup)[-1][1]["kind"] == "self_update"


def test_probe_is_read_only(home, tmp_path):
    old_layout(home, make_repo(tmp_path, "old"), "old")
    projects.init_project(make_repo(tmp_path, "alpha"), "alpha")
    (home / "config" / "projects" / "alpha.env").write_text("GITHUB_TOKEN=secret-value-123\n")
    before = snapshot(home)
    r = subprocess.run([sys.executable, "-m", "koi", "smoke"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == {"projects": {"alpha": "ok"}}
    assert snapshot(home) == before  # no db, no migration, no mkdir


def test_probe_on_empty_home_creates_nothing(tmp_path, monkeypatch):
    h = tmp_path / "nothing"
    h.mkdir()
    monkeypatch.setenv("KOI_HOME", str(h))
    assert ops.smoke_probe() == {}
    assert list(h.iterdir()) == []


def test_probe_reports_broken_config_and_missing_board(home, tmp_path):
    projects.init_project(make_repo(tmp_path, "good"), "good")
    projects.init_project(make_repo(tmp_path, "noboard"), "noboard")
    shutil.rmtree(home / "projects" / "noboard" / "board")
    (home / "config" / "projects" / "broken.yaml").write_text("project: {}\n")
    res = ops.smoke_probe()
    assert res["good"] == "ok"
    assert res["broken"].startswith("KeyError")
    assert "board folder missing" in res["noboard"]


def test_cli_smoke_prints_json(home, tmp_path, capsys):
    projects.init_project(make_repo(tmp_path, "alpha"), "alpha")
    assert cli.main(["smoke"]) == 0
    assert json.loads(capsys.readouterr().out) == {"projects": {"alpha": "ok"}}


def test_a_koi_yaml_the_new_code_cannot_load_keeps_the_old_code(home, tmp_path):
    """The projects load, but `koi up` could not start: no restart into it (real `python -m koi smoke`)."""
    projects.init_project(make_repo(tmp_path, "alpha"), "alpha")
    (home / "config" / "koi.yaml").write_text("max_parallel: 2\n")
    sup = sup_with(["alpha"])
    ok, reason = sup.smoke_check()
    assert not ok and "unknown GlobalConfig keys: max_parallel" in reason
    sup.maybe_restart()
    assert not sup.restart_requested


def test_smoke_is_hidden_from_the_command_list(capsys):
    with pytest.raises(SystemExit):
        cli.main(["nope"])
    err = capsys.readouterr().err
    assert "smoke" not in err and "\n  init, doctor  " in err


# ---------------------------------------------------------- smoke_check rules
@pytest.mark.parametrize("fn,why", [
    (proc(rc=1, stderr="Traceback: boom"), "exited with 1"),
    (proc("not json"), "unexpected"),
    (proc('{"projects": []}'), "unexpected"),
    (proc('{"other": 1}'), "unexpected"),
    (proc(json.dumps({"projects": {"alpha": "ok", "beta": "ValueError: bad"}})), "beta: ValueError: bad"),
    (proc(json.dumps({"projects": {"alpha": "ok"}})), "beta: not found"),
])
def test_failures_do_not_restart(fn, why):
    sup = sup_with(["alpha", "beta"], smoke_fn=fn)
    ok, reason = sup.smoke_check()
    assert not ok and why in reason
    sup.maybe_restart()
    assert not sup.restart_requested
    assert notes(sup)[-1][1]["kind"] == "error"


def test_timeout_and_launch_error_do_not_restart():
    def slow():
        raise subprocess.TimeoutExpired(["koi"], 60)

    def missing():
        raise FileNotFoundError("no python")

    for fn, why in ((slow, "did not finish"), (missing, "could not start")):
        sup = sup_with(["alpha"], smoke_fn=fn)
        sup.maybe_restart()
        assert not sup.restart_requested
        assert why in notes(sup)[-1][0]


def test_extra_projects_are_fine():
    sup = sup_with(["alpha"], smoke_fn=ok_for("alpha", "newcomer"))
    assert sup.smoke_check() == (True, "")


def test_secrets_are_redacted(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_envsecret")
    out = json.dumps({"projects": {"alpha": "Error: ghp_envsecret and tg-projsecret"}})
    sup = sup_with(["alpha"], smoke_fn=proc(out, stderr="ghp_envsecret"), secrets={"GEMINI_API_KEY": "tg-projsecret"})
    sup.maybe_restart()
    msg = notes(sup)[-1][0]
    assert "ghp_envsecret" not in msg and "tg-projsecret" not in msg and "***" in msg


# ------------------------------------------------------- notify once per HEAD
def test_same_failing_head_notifies_once_and_new_head_retries(repo):
    calls = []

    def failing():
        calls.append(1)
        return subprocess.CompletedProcess([], 0, '{"projects": {}}', "")

    sup = sup_with(["alpha"], smoke_fn=failing, repo=repo)
    sup.maybe_restart()
    sup.engines["alpha"].self_updated = True
    sup.maybe_restart()  # same HEAD: no new probe, no new notice
    assert len(calls) == 1 and len(notes(sup)) == 1 and not sup.restart_requested

    (repo / "fix.txt").write_text("fix")
    git("add", ".", cwd=repo)
    git("commit", "-q", "-m", "fix", cwd=repo)
    sup.smoke_fn = ok_for("alpha")
    sup.engines["alpha"].self_updated = True
    sup.maybe_restart()
    assert sup.restart_requested
