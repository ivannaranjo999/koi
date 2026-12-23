"""Only the koi process that runs a project removes the merge checkouts an earlier one left."""

from test_supervisor_web import home, make_repo, supervisor  # noqa: F401 - `home` is a fixture

from koi import config as config_mod
from koi import projects


def test_the_supervisor_removes_stale_merge_checkouts_when_a_project_joins(home, tmp_path):  # noqa: F811
    pdir = projects.init_project(make_repo(tmp_path, "alpha"), "alpha")
    stale = config_mod.load(pdir.name).runs_dir / "merge-T-009"
    stale.mkdir(parents=True)
    sup, _ = supervisor()
    sup.refresh_projects()
    assert "alpha" in sup.engines and not stale.exists()
