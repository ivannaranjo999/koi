"""Usage errors say what can be done: the choices of an argument, or the commands; runtime errors a next step."""

import argparse
import builtins
import sys

import pytest

from koi import cli, config as config_mod, projects


@pytest.fixture
def proj(repo, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    pdir = projects.init_project(repo, "demo")
    monkeypatch.chdir(repo)
    return config_mod.load(pdir.name)


def no_prompts(monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr(builtins, "input", lambda p="": pytest.fail("prompted"))


def usage_error(argv, capsys) -> str:
    with pytest.raises(SystemExit) as e:
        cli.main(argv)
    assert e.value.code == 2
    return capsys.readouterr().err


def test_service_without_action_explains_choices(capsys):
    err = usage_error(["service"], capsys)
    lines = err.splitlines()
    assert lines[0].startswith("usage: koi service")
    assert lines[1] == "koi service: error: the following arguments are required: action"
    assert lines[2] == "action is one of:"
    assert "  install    start koi at login (systemd user unit) and start it now" in lines
    assert "  uninstall  stop and remove the login service" in lines
    assert "  status     show whether the service is installed and running" in lines
    assert lines[-1] == "More: koi service -h"


def test_invalid_choice_explains_choices(capsys):
    err = usage_error(["service", "foo"], capsys)
    assert "invalid choice: 'foo'" in err
    assert "  install    start koi at login" in err
    assert "More: koi service -h" in err


@pytest.mark.parametrize("argv, line", [
    (["project"], "  ls   list the projects koi knows"),
    (["image"], "  build  build the agent image (`--tag NAME` picks its name, `--no-browser` skips Chromium and koi-shot, `--tools claude,codex,copilot,gemini` picks the agent CLIs)"),
    (["cost", "year"], "  month  since the 1st of this month (default)"),
])
def test_other_subcommands_explain_choices(argv, line, capsys):
    err = usage_error(argv, capsys)
    assert "is one of:" in err
    assert line in err.splitlines()
    assert err.rstrip().endswith(f"More: koi {argv[0]} -h")


def test_move_missing_status_lists_statuses(proj, monkeypatch, capsys):
    no_prompts(monkeypatch)
    with pytest.raises(SystemExit) as e:
        cli.main(["move", "T-1"])
    assert e.value.code == 2
    err = capsys.readouterr().err
    assert "the following arguments are required: status" in err
    assert "status is one of:" in err
    for status in cli.STATUSES:
        assert f"  {status}" in err
    assert "set aside until `koi resume T-3` puts it back" in err


def test_move_invalid_status_lists_statuses(proj, monkeypatch, capsys):
    """`koi move T-1 bogus` is a usage error with the status legend, not a traceback (T-347)."""
    no_prompts(monkeypatch)
    from koi.board import Board

    Board(proj.board_dir).create("t", "", status="backlog")
    with pytest.raises(SystemExit) as e:
        cli.main(["move", "T-001", "bogus"])
    assert e.value.code == 2
    err = capsys.readouterr().err
    assert "invalid status: 'bogus'" in err
    assert "status is one of:" in err
    for status in cli.STATUSES:
        assert f"  {status}" in err


def test_no_command_shows_the_status(monkeypatch):
    """`koi` alone is `koi status` (T-210), like `docker` lists what you can do."""
    seen = []
    monkeypatch.setattr(cli, "cmd_status", lambda a: seen.append(a.all) or 0)
    assert cli.main([]) == 0
    assert seen == [False]


def test_help_groups_the_commands_and_hides_old_names(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["-h"])
    assert e.value.code == 0
    out = capsys.readouterr().out
    for head in ("Common commands:", "Management commands:", "Reports:", "System:"):
        assert head in out
    assert "\n  todo " in out and "\n  ls " in out and "\n  edit " in out and "\n  why " in out
    for old in ("goal", "new", "queue", "done", "move", "actions", "jobs", "skills", "smoke"):
        assert f"\n  {old} " not in out, old


def test_unknown_command_lists_commands(capsys):
    err = usage_error(["nope"], capsys)
    assert "invalid choice: 'nope'" in err
    assert "commands:" in err and "  status    What koi is doing" in err
    assert "choose from" not in err  # the hidden aliases are never listed


def test_help_output_unchanged(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["service", "-h"])
    assert e.value.code == 0
    out = capsys.readouterr().out
    assert "is one of" not in out and "More:" not in out


def test_missing_argument_without_choices_still_points_at_help(capsys):
    err = usage_error(["new"], capsys)
    assert "the following arguments are required: title" in err
    assert "More: koi new -h" in err
    assert "is one of" not in err


def test_unknown_ticket_prints_next_step_and_exits_1(proj, capsys):
    assert cli.main(["show", "T-999"]) == 1
    err = capsys.readouterr().err
    assert "koi: no ticket T-999" in err
    assert "koi ls -a" in err


def test_every_choice_has_an_explanation():
    """A new command or choice must come with its explanation in CHOICE_HELP."""
    parser = cli._build_parser()
    sub = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    checked = 0
    for name, child in sub.choices.items():
        for a in child._actions:
            if a.option_strings or not a.choices or isinstance(a, argparse._SubParsersAction):
                continue
            missing = [c for c in a.choices if not cli.choice_help(name, a.dest, c)]
            assert not missing, f"koi {name} {a.dest}: no explanation for {missing}"
            checked += 1
    assert checked >= 5


def _state(paths_mod, gate):
    import json
    p = paths_mod.state_json(); p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"supervisor": {"running": True}, "gate_info": gate}))


def test_cli_status_gate_line_and_digest(proj, monkeypatch, capsys):
    """T-221: `koi status` names the limit only while the supervisor lives; `koi digest` does not crash."""
    from koi import paths
    gate = {"kind": "slow_band", "allowed": 1, "max": 3, "setting": "billing.slow_band",
            "message": "Slowed to 1 of 3 agents: usage is close to your limit"}
    _state(paths, gate)
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: 123)
    assert cli.main(["status"]) == 0
    assert "agents --- 0/3 usage line" in capsys.readouterr().out
    _state(paths, {**gate, "allowed": 3})  # full capacity: no line
    cli.main(["status"])
    assert "usage line" not in capsys.readouterr().out
    _state(paths, gate)
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)  # supervisor died without clearing the flag
    cli.main(["status"])
    assert "usage line" not in capsys.readouterr().out
    assert cli.main(["digest"]) == 0


@pytest.mark.parametrize("argv", [["issues", "sync"], ["system", "issues", "sync"]])
def test_the_removed_board_copy_is_an_unknown_command(proj, capsys, argv):
    """T-570: no alias and no transition message."""
    assert "invalid choice: 'issues'" in usage_error(argv, capsys)
