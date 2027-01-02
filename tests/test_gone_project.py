"""A project deleted while koi runs must not stop the others (all work stood still once: the loop failed each tick)."""

import shutil

from test_supervisor_web import home, make_repo, supervisor  # noqa: F401 - `home` is a fixture

from koi import config as config_mod
from koi import home_layout, paths, projects


def two(tmp_path):
    for name in ("alpha", "beta"):
        projects.init_project(make_repo(tmp_path, name), name)
    sup, _ = supervisor()
    sup.refresh_projects()
    assert set(sup.engines) == {"alpha", "beta"}
    return sup


def test_a_deleted_project_leaves_and_the_other_goes_on(home, tmp_path):  # noqa: F811
    sup = two(tmp_path)
    cfg = sup.engines["alpha"].cfg
    paths.project_config("alpha").unlink()
    shutil.rmtree(cfg.repo)
    shutil.rmtree(cfg.db_path.parent)
    sup.tick()
    assert set(sup.engines) == {"beta"}
    assert "alpha" not in sup.sub_budget._streams
    assert sup.sub_budget.cfg.billing.max_parallel == sup.engines["beta"].cfg.billing.max_parallel


def test_a_missing_repository_joins_again_when_it_is_back(home, tmp_path):  # noqa: F811
    sup = two(tmp_path)
    repo = config_mod.load("alpha").repo
    away = repo.rename(repo.with_name("away"))
    sup.refresh_projects()
    sup.refresh_projects()
    assert set(sup.engines) == {"beta"}
    away.rename(repo)
    sup.refresh_projects()
    assert set(sup.engines) == {"alpha", "beta"}


def test_an_error_that_cannot_be_recorded_does_not_stop_the_tick(home, tmp_path, monkeypatch, capsys):  # noqa: F811
    sup = two(tmp_path)
    e = sup.engines["alpha"]

    def fails(*a, **k):
        raise RuntimeError("readonly database")

    monkeypatch.setattr(e, "notify", fails)
    sup._guard(e, fails)
    assert "readonly database" in capsys.readouterr().err


def test_the_folder_of_kai_is_known(tmp_path):
    (tmp_path / "kai").mkdir()
    assert home_layout.unknown_leftovers(tmp_path) == []
