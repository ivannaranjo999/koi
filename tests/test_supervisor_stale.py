"""Only the koi process that runs a project removes the merge checkouts an earlier one left."""

from test_supervisor_web import home, make_repo, supervisor  # noqa: F401 - `home` is a fixture

from koi import config as config_mod
from koi import projects
from koi import supervisor as supervisor_mod
from koi.supervisor_parts import restart


def test_the_supervisor_removes_stale_merge_checkouts_when_a_project_joins(home, tmp_path):  # noqa: F811
    pdir = projects.init_project(make_repo(tmp_path, "alpha"), "alpha")
    stale = config_mod.load(pdir.name).runs_dir / "merge-T-009"
    stale.mkdir(parents=True)
    sup, _ = supervisor()
    sup.refresh_projects()
    assert "alpha" in sup.engines and not stale.exists()


def test_a_restart_waits_for_the_merge_tests_but_not_forever(home, tmp_path, monkeypatch):  # noqa: F811
    projects.init_project(make_repo(tmp_path, "alpha"), "alpha")
    sup, _ = supervisor()
    sup.refresh_projects()
    e = sup.engines["alpha"]
    e._merges["T-009"] = {"kind": "merge"}
    assert sup._restart_waits() and not e._merge_slot_free()
    now = supervisor_mod.time.monotonic()
    monkeypatch.setattr(supervisor_mod.time, "monotonic", lambda: now + restart.RESTART_WAIT_MIN * 60 + 1)
    assert not sup._restart_waits() and not e.restart_pending
    e._merges.clear()
    assert not sup._restart_waits()
