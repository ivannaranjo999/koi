"""`koi delete project` and `koi create project NAME --restore`."""
import hashlib
import subprocess

import pytest
import yaml

from koi import cli, config as config_mod, paths, project_docker, project_removal, projects
from koi.board import Board
from koi.commands import project_delete
from koi.engine import Engine
from koi.runners import RunState
from koi.store import Store
from koi.supervisor import Supervisor

from conftest import make_repo
from test_supervisor_web import home, supervisor  # noqa: F401 - `home` is a fixture


@pytest.fixture(autouse=True)
def no_docker(monkeypatch):
    monkeypatch.setattr(project_docker, "available", lambda: False)


def _project(tmp_path, name):
    (tmp_path / name).mkdir()
    repo = make_repo(tmp_path / name)
    projects.init_project(repo, name)
    Board(paths.board_dir(name)).create(f"{name} idea")
    paths.project_env(name).write_text("TOKEN=secret\n")
    store = Store(paths.project_db(name))
    store.event("notice", f"{name} history")
    store.set("unreleased_tickets", '["T-9"]')
    paths.house_rules(name).write_text("- a: b\n")
    return repo


def _tree(top):
    """Every file and link below `top` with its bytes."""
    return {str(p.relative_to(top)): (str(p.readlink()) if p.is_symlink() else hashlib.sha256(p.read_bytes()).hexdigest())
            for p in sorted(top.rglob("*")) if p.is_symlink() or p.is_file()
            if not p.name.endswith(("-wal", "-shm"))}


def _koi(*argv):
    return cli.main([*argv])


def test_delete_while_koi_runs_leaves_the_other_project_working(home, tmp_path, monkeypatch, capsys):
    repo = _project(tmp_path, "alpha")
    _project(tmp_path, "beta")
    sup, _ = supervisor(agent=lambda role, spec: None)
    sup.refresh_projects()
    for e in sup.engines.values():
        e.runner.poll = lambda handle, wd: RunState(True)
        e.runner.stopped = []
        e.runner.stop = e.runner.stopped.append
    sup.tick()
    alpha = sup.engines["alpha"]
    assert alpha.store.active_runs()
    before = _tree(repo)
    monkeypatch.setattr(cli, "_pid_alive", lambda: 123)
    monkeypatch.setattr(project_delete.time, "sleep", lambda s: sup.tick())
    budget = sup.sub_budget

    assert _koi("delete", "project", "alpha", "--yes") == 0

    assert list(sup.engines) == ["beta"] and sup.sub_budget is budget and sup.engines["beta"].budget is budget
    assert alpha.runner.stopped
    sup.tick()
    assert list(sup.engines) == ["beta"]
    assert not paths.project_dir("alpha").exists() and not paths.project_state_dir("alpha").exists()
    assert _tree(repo) == before
    out = capsys.readouterr().out
    assert "running agents:          1" in out and "done but not released:   1 (T-9)" in out
    assert f"The repository was not touched: {repo}" in out
    kept = project_removal.copies("alpha")[-1]
    assert [r["status"] for r in Store(kept / "state" / "koi.db").runs()] == ["interrupted"]


def test_default_keeps_the_data_and_restore_brings_it_back(home, tmp_path, capsys):
    repo = _project(tmp_path, "alpha")
    folders = (paths.project_dir("alpha"), paths.project_state_dir("alpha"))
    before = [_tree(f) for f in folders]
    settings, env, repo_before = paths.project_config("alpha").read_bytes(), paths.project_env("alpha").read_bytes(), _tree(repo)

    assert _koi("delete", "project", "alpha", "--yes") == 0
    assert config_mod.projects() == [] and _tree(repo) == repo_before
    assert paths.removed_dir().stat().st_mode & 0o777 == 0o700
    out = capsys.readouterr().out
    assert "koi create project alpha --restore" in out and "koi has no project now" in out

    assert _koi("create", "project", "alpha", "--restore") == 0
    assert config_mod.projects() == ["alpha"]
    assert paths.project_config("alpha").read_bytes() == settings and paths.project_env("alpha").read_bytes() == env
    assert [_tree(f) for f in folders] == before
    assert [t.title for t in Board(paths.board_dir("alpha")).tickets()] == ["alpha idea"]
    assert not (paths.removed_dir() / "alpha").exists()


def test_restore_refuses_a_name_in_use_and_an_unknown_one(home, tmp_path, capsys):
    _project(tmp_path, "alpha")
    assert _koi("create", "project", "alpha", "--restore") == 1
    assert _koi("create", "project", "nope", "--restore") == 1
    assert _koi("create", "project", "../x", "--restore") == 1
    assert "there is a project alpha already" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        _koi("create", "project", "alpha", "--restore", "--repo", ".")


def test_purge_removes_the_project_and_nothing_of_another(home, tmp_path, monkeypatch):
    repo = _project(tmp_path, "alpha")
    _project(tmp_path, "alpha-2")
    for name in ("alpha", "alpha-2"):
        paths.config_backups_dir().mkdir(parents=True, exist_ok=True)
        (paths.config_backups_dir() / f"20270101T000000000000Z-projects__{name}.env").write_text("TOKEN=old\n")
    paths.checked_projects_file().write_text("alpha\nalpha-2\n")
    calls = []

    def docker(*args, run=None):
        calls.append(args)
        out = {"ps": "koi-run-alpha-x-1\n", "image": "alpha\n"}.get(args[0], "")
        return subprocess.CompletedProcess(args, 0, out, "")

    monkeypatch.setattr(project_docker, "available", lambda: True)
    monkeypatch.setattr(project_docker, "_docker", docker)
    other = [_tree(paths.project_dir("alpha-2")), _tree(paths.project_state_dir("alpha-2")),
             paths.project_config("alpha-2").read_bytes(), paths.project_env("alpha-2").read_bytes()]
    before = _tree(repo)

    assert _koi("delete", "project", "alpha", "--purge", "--yes") == 0

    left = [str(p) for p in paths.home().rglob("*") if p.name in ("alpha", "alpha.yaml", "alpha.env")
            or p.name.endswith("__alpha.env")]
    assert left == [] and config_mod.projects() == ["alpha-2"]
    assert paths.checked_projects_file().read_text() == "alpha-2\n"
    assert (paths.config_backups_dir() / "20270101T000000000000Z-projects__alpha-2.env").exists()
    assert [_tree(paths.project_dir("alpha-2")), _tree(paths.project_state_dir("alpha-2")),
            paths.project_config("alpha-2").read_bytes(), paths.project_env("alpha-2").read_bytes()] == other
    assert _tree(repo) == before
    assert ("rm", "-f", "koi-run-alpha-x-1") in calls and ("rmi", "koi-agent-alpha:latest") in calls
    assert not any("koi-agent:latest" in c for c in calls)


def test_purge_of_a_deleted_project(home, tmp_path):
    _project(tmp_path, "alpha")
    assert _koi("delete", "project", "alpha", "--yes") == 0
    assert _koi("delete", "project", "alpha", "--yes") == 1  # says that it is deleted already
    assert _koi("delete", "project", "alpha", "--purge", "--yes") == 0
    assert not (paths.removed_dir() / "alpha").exists()


def test_purge_also_takes_what_an_interrupted_delete_left(home, tmp_path):
    _project(tmp_path, "alpha")
    project_removal.move_settings("alpha", project_removal.new_copy("alpha"))
    assert _koi("delete", "project", "alpha", "--purge", "--yes") == 0
    assert not paths.project_dir("alpha").exists() and not paths.project_state_dir("alpha").exists()


def test_image_another_project_uses_stays(home, tmp_path, monkeypatch):
    _project(tmp_path, "alpha")
    _project(tmp_path, "beta")
    path = paths.project_config("beta")
    raw = yaml.safe_load(path.read_text())
    raw.setdefault("runner", {})["image"] = "koi-agent-alpha:latest"
    path.write_text(yaml.safe_dump(raw))
    monkeypatch.setattr(project_docker, "_docker", lambda *a, run=None: subprocess.CompletedProcess(a, 0, "alpha\n", ""))
    assert project_docker.own_image("alpha") is None


@pytest.mark.parametrize("argv, answer", [(["--dry-run"], None), (["--purge", "--dry-run"], None), ([], "n")])
def test_dry_run_and_no_change_nothing(home, tmp_path, monkeypatch, capsys, argv, answer):
    repo = _project(tmp_path, "alpha")
    _koi("get", "projects")
    before = _tree(paths.home()), _tree(repo)
    if answer:
        monkeypatch.setattr("koi.prompt.interactive", lambda args=None: True)
        monkeypatch.setattr("builtins.input", lambda *a: answer)
    assert _koi("delete", "project", "alpha", *argv) == 0
    assert (_tree(paths.home()), _tree(repo)) == before
    assert "open tickets:            1" in capsys.readouterr().out


def test_without_input_it_needs_yes(home, tmp_path, monkeypatch, capsys):
    _project(tmp_path, "alpha")
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    with pytest.raises(SystemExit) as e:
        _koi("--no-input", "delete", "project", "alpha")
    assert e.value.code == 2 and "--yes" in capsys.readouterr().err and config_mod.projects() == ["alpha"]
    assert _koi("--no-input", "delete", "project", "alpha", "--yes") == 0 and config_mod.projects() == []


@pytest.mark.parametrize("name", ["nope", "..", "../alpha", "a/b", "/etc"])
def test_wrong_name_changes_nothing(home, tmp_path, capsys, name):
    _project(tmp_path, "alpha")
    _koi("get", "projects")  # the first command of a new home writes its own files
    before = _tree(tmp_path), _tree(paths.home())
    assert _koi("delete", "project", name, "--purge", "--yes") == 1
    assert (_tree(tmp_path), _tree(paths.home())) == before
    assert "projects: alpha" in capsys.readouterr().err


def test_a_link_is_removed_but_not_what_it_points_to(home, tmp_path):
    _project(tmp_path, "alpha")
    outside = tmp_path / "outside"
    paths.project_dir("alpha").rename(outside)
    paths.project_dir("alpha").symlink_to(outside)
    assert _koi("delete", "project", "alpha", "--purge", "--yes") == 0
    assert (outside / "house-rules.md").exists() and not paths.project_dir("alpha").is_symlink()


def test_a_repository_inside_the_data_is_refused(home, tmp_path, capsys):
    _project(tmp_path, "alpha")
    inside = paths.project_dir("alpha") / "code"
    inside.mkdir()
    path = paths.project_config("alpha")
    raw = yaml.safe_load(path.read_text())
    raw["project"]["repo"] = str(inside)
    path.write_text(yaml.safe_dump(raw))
    assert _koi("delete", "project", "alpha", "--purge", "--yes") == 1
    assert config_mod.projects() == ["alpha"] and "lies inside" in capsys.readouterr().err


def test_a_busy_koi_keeps_the_project(home, tmp_path, monkeypatch, capsys):
    _project(tmp_path, "alpha")
    paths.state_json().parent.mkdir(parents=True, exist_ok=True)
    paths.state_json().write_text('{"projects": {"alpha": {}}}')
    monkeypatch.setattr(cli, "_pid_alive", lambda: 123)
    monkeypatch.setattr(project_delete, "WAIT_SECONDS", 0)
    assert _koi("delete", "project", "alpha", "--yes") == 1
    assert config_mod.projects() == ["alpha"] and not project_removal.copies("alpha")
    assert "koi is busy" in capsys.readouterr().err


def test_kai_is_told_to_pass_it_on(home, tmp_path, monkeypatch, capsys):
    _project(tmp_path, "alpha")
    monkeypatch.setenv("KOI_KAI", "1")
    assert _koi("delete", "project", "alpha") != 0
    assert "run this on your computer: koi delete project alpha" in capsys.readouterr().err
    assert config_mod.projects() == ["alpha"]


def test_a_run_left_behind_is_stopped_while_koi_is_down(home, tmp_path, monkeypatch, capsys):
    repo = _project(tmp_path, "alpha")
    store = Store(paths.project_db("alpha"))
    ticket = Board(paths.board_dir("alpha")).tickets()[0]
    store.update_run(store.add_run(ticket.id, "builder", "m"), status="running", handle="fake:1")
    stopped = []
    runner = type("R", (), {"kind": "fake", "stop": staticmethod(stopped.append)})()
    monkeypatch.setattr(project_delete, "Engine", lambda cfg: Engine(cfg, runner=runner, notifier=lambda *a, **k: None))
    before = _tree(repo)
    assert _koi("delete", "project", "alpha", "--dry-run") == 0
    assert f"running agents:          1 (builder on {ticket.id})" in capsys.readouterr().out and not stopped
    assert _koi("delete", "project", "alpha", "--yes") == 0
    assert stopped == ["fake:1"] and _tree(repo) == before
    kept = project_removal.copies("alpha")[-1]
    assert [r["status"] for r in Store(kept / "state" / "koi.db").runs()] == ["interrupted"]
