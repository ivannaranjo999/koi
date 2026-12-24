"""Applying a settings-type human action: explicit human calls only, validated, resolves the action."""
import yaml

from koi import cli, human_actions, ops, paths, projects
from koi.board import Board
from koi.web import common as common_mod, api_activity


def setup(cfg, monkeypatch, setting, name="x"):
    if not paths.project_config("proj").exists():
        projects.init_project(cfg.repo, "proj")
    board = Board.for_config(cfg)
    t = board.create("T")
    acts = human_actions.normalize([{"what": "set it", "setting": setting}, {"what": "plain"}], "programmer")
    board.update(t.id, human_actions=acts)
    monkeypatch.setattr(cli, "_cfg", lambda args: cfg)
    return board, t


GOOD = {"scope": "project", "name": "proj", "key": "git.work_branch", "value": "koi/dev"}


def conf():
    return yaml.safe_load(paths.project_config("proj").read_text())


def test_apply_valid_changes_only_that_key(cfg, monkeypatch):
    board, t = setup(cfg, monkeypatch, GOOD)
    before = conf()
    assert "applied" in ops.resolve_human_action(board, t.id, "a1", apply=True)
    c = conf()
    assert c["git"]["work_branch"] == "koi/dev"
    assert {k: v for k, v in c.items() if k != "git"} == {k: v for k, v in before.items() if k != "git"}
    assert board.get(t.id).human_actions[0]["status"] == "resolved"


def test_invalid_refused_and_untouched(cfg, monkeypatch, capsys):
    for bad in ({**GOOD, "key": "nope"}, {**GOOD, "scope": "global"}, {**GOOD, "name": "ghost"},
                {**GOOD, "key": "limits.max_conflict_retries", "value": "abc"},
                {"scope": "secret_shared", "key": "ANTHROPIC_API_KEY", "value": "x"}):
        board, t = setup(cfg, monkeypatch, bad)
        before = paths.project_config("proj").read_text()
        assert cli.main(["actions", "apply", t.id, "A1", "--yes"]) == 1
        assert paths.project_config("proj").read_text() == before
        assert board.get(t.id).human_actions[0]["status"] == "open"
        assert not human_actions.can_apply(board.get(t.id).human_actions[0])
    board, t = setup(cfg, monkeypatch, GOOD)
    before = paths.project_config("proj").read_text()
    assert cli.main(["actions", "apply", t.id, "A2", "--yes"]) == 1  # no setting
    assert cli.main(["actions", "apply", t.id, "A9", "--yes"]) == 1
    assert paths.project_config("proj").read_text() == before


def test_cli_confirmation(cfg, monkeypatch):
    board, t = setup(cfg, monkeypatch, GOOD)
    monkeypatch.setattr("koi.prompt.confirm", lambda *a, **k: False)
    assert cli.main(["actions", "apply", t.id, "A1"]) == 1
    assert board.get(t.id).human_actions[0]["status"] == "open"
    monkeypatch.setattr("koi.prompt.confirm", lambda *a, **k: True)
    assert cli.main(["actions", "apply", t.id, "A1"]) == 0
    assert conf()["git"]["work_branch"] == "koi/dev"


def test_api_apply_and_can_apply_flag(cfg, monkeypatch):
    board, t = setup(cfg, monkeypatch, GOOD)
    monkeypatch.setattr(common_mod, "load_project", lambda n: cfg)
    monkeypatch.setattr(api_activity.config_mod, "projects", lambda: ["test"])
    acts = {a["id"]: a for a in api_activity.actions_view()["actions"]}
    assert acts["A1"]["can_apply"] is True and "can_apply" not in acts["A2"]
    try:
        api_activity.resolve_action(t.id, "A2", {"project": "test"}, apply=True)
        raise AssertionError("expected ApiError")
    except api_activity.ApiError as e:
        assert e.status == 400
    assert api_activity.resolve_action(t.id, "A1", {"project": "test"}, apply=True)["ok"]
    assert conf()["git"]["work_branch"] == "koi/dev"


def test_resolve_and_finish_never_write_config(cfg, monkeypatch):
    board, t = setup(cfg, monkeypatch, GOOD)
    before = paths.project_config("proj").read_text()
    ops.resolve_human_action(board, t.id, "A1")  # plain resolve
    assert paths.project_config("proj").read_text() == before
    import inspect
    from koi import engine
    assert "human_actions.apply" not in inspect.getsource(engine) and "apply=True" not in inspect.getsource(engine)
