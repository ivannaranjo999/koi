"""`billing.reserve_for_me` and `billing.pace` are machine-wide only (T-685): the usage is one pool for the machine."""
import datetime as dt
import os

import pytest
import yaml

from koi import cli, doctor, gone, human_actions, machine_billing, paths, projects, prompt, settings, shared_budget
from koi import usage
from koi import config as config_mod
from koi.board import Board
from koi.views import usage as usage_view
from test_supervisor_web import home, make_repo, supervisor  # noqa: F401 - `home` is a fixture

NOW = dt.datetime.now(dt.timezone.utc)
# half of the week passed, 60% used: 15 ahead with the default reserve 0.3, 15 under the pace with none
TEXT = ("using your subscription\nCurrent session: 5% used · resets 3pm (UTC)\n"
        "Current week (all models): 60% used · resets {:%b %d at %-I:%M%p} (UTC)\n".format(NOW + dt.timedelta(days=3.5)))


def _machine(**billing):
    raw = yaml.safe_load(paths.global_config().read_text())
    raw["defaults"]["billing"] = {"max_parallel": 2, **billing}
    before = machine_billing.stamp()
    paths.global_config().write_text(yaml.safe_dump(raw))
    os.utime(paths.global_config(), ns=(before + 10**9, before + 10**9))  # a coarse clock must not hide the change


def _project(tmp_path, name, **billing):
    projects.init_project(make_repo(tmp_path, name), name)
    path = paths.project_config(name)
    raw = yaml.safe_load(path.read_text())
    raw["billing"].update(billing)
    path.write_text(yaml.safe_dump(raw))


def _two(tmp_path, first="alpha"):
    """Two projects with different leftovers of earlier versions; `first` joins first."""
    _project(tmp_path, "alpha", reserve_for_me=0.1, pace="burst", max_parallel=2)
    _project(tmp_path, "beta", reserve_for_me=0.9, max_parallel=4)
    sup, _ = supervisor(TEXT)
    sup.only = None
    names = [first, "beta" if first == "alpha" else "alpha"]
    real = config_mod.projects
    config_mod.projects = lambda: names
    try:
        sup.refresh_projects()
    finally:
        config_mod.projects = real
    assert list(sup.engines) == names
    for e in sup.engines.values():
        Board(e.cfg.board_dir).create(f"{e.cfg.name} idea")
    return sup


def _view(sup):
    """Everything the account is judged by: the pause decision, its restart time and the table."""
    g = sup.sub_budget.gate()
    return (g.allowed, g.kind, g.resume_at and g.resume_at.replace(second=0, microsecond=0),
            [(w["name"], w["target"], w["ahead"], w["state"]) for w in g.windows], sup._shared_max(), sup.ceiling())


def test_load_order_joining_and_leaving_change_nothing(home, tmp_path):
    sup = _two(tmp_path, "alpha")
    first = _view(sup)
    assert first[:2] == (0, "week_pace") and first[4] == 4  # the default reserve 0.3; the largest max_parallel
    assert {n: e.cfg.billing.max_parallel for n, e in sup.engines.items()} == {"alpha": 2, "beta": 4}

    other, _ = supervisor(TEXT)
    for name in ("beta", "alpha"):  # the other order, one at a time
        other.engines[name] = other.engine_factory(config_mod.load(name), shared_budget.join(other, config_mod.load(name)))
        shared_budget.refresh(other)
    assert _view(other) == first

    alpha = sup.engines.pop("alpha")
    shared_budget.left(sup, "alpha")
    assert _view(sup)[:4] == first[:4] and sup._shared_max() == 4
    sup.engines["alpha"] = alpha
    beta = sup.engines.pop("beta")
    shared_budget.left(sup, "beta")
    assert _view(sup)[:4] == first[:4] and sup._shared_max() == 2  # the cap follows who is on the budget
    sup.engines["beta"] = beta
    shared_budget.refresh(sup)
    assert _view(sup) == first


def test_a_change_in_koi_yaml_counts_at_once(home, tmp_path):
    sup = _two(tmp_path)
    sup.tick()
    assert sup.last_gate_info["allowed"] == 0 and sup.last_gate_info["max"] == 4
    assert all(e.usage_paused() for e in sup.engines.values())
    _machine(reserve_for_me=0.0, pace="session")  # no restart, no project file touched
    sup.tick()
    assert sup.sub_budget.gate().allowed == 4 and not any(e.usage_paused() for e in sup.engines.values())
    assert {(e.cfg.billing.reserve_for_me, e.cfg.billing.pace) for e in sup.engines.values()} == {(0.0, "session")}


def test_a_koi_yaml_in_the_middle_of_an_edit_keeps_what_counted(home, tmp_path):
    _machine(reserve_for_me=0.0)
    sup = _two(tmp_path)
    for broken in ("defaults:\n  billing: {pace: fast}\n", "defaults: [\n"):
        paths.global_config().write_text(broken)
        os.utime(paths.global_config(), ns=(1, len(broken)))
        shared_budget.follow(sup)
        assert sup.sub_budget.cfg.billing.reserve_for_me == 0.0 and sup.sub_budget.cfg.billing.pace == "even"


def test_get_usage_without_a_project_agrees_with_the_pause_decision(home, tmp_path):
    _machine(reserve_for_me=0.0)
    sup = _two(tmp_path)
    decided = [(w["name"], w["target"], w["ahead"], w["state"]) for w in sup.sub_budget.gate().windows]
    u = usage.parse(TEXT)
    for cfg in (None, config_mod.load("alpha"), config_mod.load("beta")):
        shown = [(w["name"], w["target"], w["ahead"], w["state"]) for w in usage_view.windows(u, cfg)]
        assert shown == decided
    assert decided[1][1] == 50  # half of the week, nothing kept back


def test_setting_one_for_a_project_is_refused_and_names_the_command(home, tmp_path, capsys, monkeypatch):
    _project(tmp_path, "alpha")
    for argv, command in ((["set", "config", "billing.reserve_for_me", "0.2", "-p", "alpha"], "billing.reserve_for_me 0.2"),
                          (["-p", "alpha", "set", "config", "billing.pace", "burst"], "billing.pace burst"),
                          (["set", "config", "billing.pace", "--default", "-p", "alpha"], "billing.pace --default")):
        assert cli.main(argv) == 1
        assert f"`koi set config {command}` without -p" in capsys.readouterr().err
    with pytest.raises(ValueError, match="koi set config billing.pace"):
        settings.set_value("project", "alpha", "billing.pace", "burst")
    assert "reserve_for_me" not in paths.project_config("alpha").read_text()
    with pytest.raises(ValueError, match="without -p"):
        human_actions.check_setting({"id": "A1", "setting": {"scope": "project", "name": "alpha",
                                                             "key": "billing.pace", "value": "burst"}})

    _machine()  # as a block: koi does not edit a mapping written on one line
    monkeypatch.chdir(config_mod.load("alpha").repo)  # inside a repository folder, without -p
    assert cli.main(["set", "config", "billing.reserve_for_me", "0.2"]) == 0
    assert yaml.safe_load(paths.global_config().read_text())["defaults"]["billing"]["reserve_for_me"] == 0.2
    assert "reserve_for_me" not in paths.project_config("alpha").read_text()


def test_the_menu_refuses_one_for_a_project_too(home, tmp_path, capsys, monkeypatch):
    _project(tmp_path, "alpha")

    def pick(label, options, **kw):
        if label == "Which group?":
            return next(i for i, o in enumerate(options) if o.startswith("billing:"))
        if label == "Which setting?":
            return next(i for i, o in enumerate(options) if o.startswith("billing.pace ="))
        return 0  # set a new value

    monkeypatch.setattr(prompt, "interactive", lambda args=None: True)
    monkeypatch.setattr(prompt, "choose", pick)
    monkeypatch.setattr(prompt, "confirm", lambda *a, **kw: False)
    assert cli.main(["set", "config", "-p", "alpha"]) == 0
    assert "`koi set config billing.pace VALUE` without -p" in capsys.readouterr().err


def test_get_shows_the_machine_value_with_and_without_a_project(home, tmp_path, capsys):
    _machine(reserve_for_me=0.2)
    _project(tmp_path, "alpha", reserve_for_me=0.1)
    _project(tmp_path, "beta")
    for argv in (["-p", "alpha", "get", "config", "billing.reserve_for_me", "--show-origin"],
                 ["get", "config", "billing.reserve_for_me", "--show-origin"]):
        assert cli.main(argv) == 0
        assert capsys.readouterr().out.strip() == "0.2\tmachine-wide"
    assert cli.main(["get", "config"]) == 0  # no project in this folder: the list still has them
    assert "billing.reserve_for_me" in capsys.readouterr().out
    assert settings.resolve(None, "billing.pace")["origin"] == "built-in default"
    assert settings.get("global_default", None, "billing.pace")["restart"] is False


def test_a_leftover_project_value_has_no_effect_and_doctor_names_it(home, tmp_path):
    _machine(reserve_for_me=0.2, pace="week")
    _project(tmp_path, "alpha", reserve_for_me="lots", pace="fast")
    before = paths.project_config("alpha").read_text()
    cfg = config_mod.load("alpha")  # an unusable value does not stop koi
    assert (cfg.billing.reserve_for_me, cfg.billing.pace) == (0.2, "week")
    warns = [c for c in doctor.check_old_settings(cfg) if c.status == "warn"]
    assert [c.detail.split("`")[1] for c in warns] == list(machine_billing.KEYS)
    assert all(str(cfg.config_path) in c.detail and "koi set config" in c.fix for c in warns)
    assert paths.project_config("alpha").read_text() == before  # never rewritten


@pytest.mark.parametrize("billing", [None, {}, {"pace": "burst"}])
def test_an_empty_billing_section_does_not_hide_the_machine_values(home, tmp_path, billing):
    _machine(reserve_for_me=0.2)
    _project(tmp_path, "alpha")
    path = paths.project_config("alpha")
    path.write_text(yaml.safe_dump({**yaml.safe_load(path.read_text()), "billing": billing}))
    assert config_mod.load("alpha").billing.reserve_for_me == 0.2
    assert bool(doctor.check_old_settings(config_mod.load("alpha"))) == bool(billing)


def test_a_project_that_is_gone_leaves_the_shared_cap(home, tmp_path):
    sup = _two(tmp_path)
    paths.project_config("beta").unlink()
    gone.drop(sup)
    assert list(sup.engines) == ["alpha"] and sup._shared_max() == 2
