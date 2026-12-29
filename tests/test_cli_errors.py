"""Usage errors say what can be done: the choices of an argument, or the commands; runtime errors a next step."""

import argparse
import builtins
import sys

import pytest

from koi import board, cli, config as config_mod, projects
from koi.commands import daemon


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
    err = usage_error(["system", "service"], capsys)
    lines = err.splitlines()
    assert lines[0].startswith("usage: koi system service")
    assert lines[1] == "koi system service: error: the following arguments are required: action"
    assert lines[2] == "action is one of:"
    assert "  install    start koi at login (systemd user unit) and start it now" in lines
    assert "  uninstall  stop and remove the login service" in lines
    assert "  status     show whether the service is installed and running" in lines
    assert lines[-1] == "More: koi system service -h"


def test_invalid_choice_explains_choices(capsys):
    err = usage_error(["system", "service", "foo"], capsys)
    assert "invalid choice: 'foo'" in err
    assert "  install    start koi at login" in err
    assert "More: koi system service -h" in err


@pytest.mark.parametrize("argv, line, more", [
    (["project"], "  add  add an existing git repository: `koi project add PATH`", "koi project -h"),
    (["system", "image"], "  build  build the agent image (`--tag NAME` picks its name, `--no-browser` skips Chromium and koi-shot, `--tools claude,codex,copilot,gemini` picks the agent CLIs)",
     "koi system image -h"),
    (["get", "cost", "year"], "  month  since the 1st of this month (default)", "koi get cost -h"),
])
def test_other_subcommands_explain_choices(argv, line, more, capsys):
    err = usage_error(argv, capsys)
    assert "is one of:" in err
    assert line in err.splitlines()
    assert err.rstrip().endswith(f"More: {more}")


def test_edit_without_options_says_what_to_change(proj, monkeypatch, capsys):
    no_prompts(monkeypatch)
    err = usage_error(["edit", "T-1"], capsys)
    assert "say what to change: --priority N" in err and "--status S" in err


def test_edit_invalid_status_lists_statuses(proj, monkeypatch, capsys):
    """`koi edit T-1 --status bogus` is a usage error with the status legend, not a traceback (T-347)."""
    no_prompts(monkeypatch)
    from koi.board import Board

    Board(proj.board_dir).create("t", "", status="backlog")
    err = usage_error(["edit", "T-001", "--status", "bogus"], capsys)
    assert "invalid status: 'bogus'" in err
    assert "status is one of:" in err
    for status in board.STATUSES:
        assert f"  {status}" in err
    assert "set aside until `koi resume T-3` puts it back" in err


def test_no_command_shows_the_status(monkeypatch):
    """`koi` alone is `koi status` (T-210), like `docker` lists what you can do."""
    seen = []
    monkeypatch.setattr(daemon, "cmd_status", lambda a: seen.append(a.all) or 0)
    assert cli.main([]) == 0
    assert seen == [False]


def test_help_groups_the_commands_and_hides_smoke(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["-h"])
    assert e.value.code == 0
    out = capsys.readouterr().out
    for head in ("Common commands:", "Verbs (koi VERB THING", "Management commands:", "System:"):
        assert head in out
    assert "\n  todo " in out and "\n  get " in out and "\n  edit " in out and "\n  show " not in out
    assert "\n  smoke " not in out


def test_unknown_command_lists_commands(capsys):
    err = usage_error(["nope"], capsys)
    assert "invalid choice: 'nope'" in err
    assert "commands:" in err and "  status    What koi is doing" in err
    assert "choose from" not in err  # argparse's flat list also has the internal `smoke`


def test_help_output_unchanged(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["system", "service", "-h"])
    assert e.value.code == 0
    out = capsys.readouterr().out
    assert "is one of" not in out and "More:" not in out


def test_missing_argument_without_choices_still_points_at_help(capsys):
    err = usage_error(["idea", "--ready"], capsys)
    assert "the following arguments are required: text" in err
    assert "More: koi idea -h" in err
    assert "is one of" not in err


def test_unknown_ticket_prints_next_step_and_exits_1(proj, capsys):
    assert cli.main(["get", "T-999"]) == 1
    err = capsys.readouterr().err
    assert "koi: no ticket T-999" in err
    assert "koi get tickets -a" in err


def test_every_choice_has_an_explanation():
    """A new command or choice must come with its explanation in CHOICE_HELP."""
    parser = cli._build_parser()
    sub = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    system = next(a for a in sub.choices["system"]._actions if isinstance(a, argparse._SubParsersAction))
    checked = 0
    for name, child in [*sub.choices.items(), *system.choices.items()]:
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
    """T-221: `koi status` names the limit only while the supervisor lives; `koi get digest` does not crash."""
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
    assert cli.main(["get", "digest"]) == 0


@pytest.mark.parametrize("argv", [["issues", "sync"], ["system", "issues", "sync"]])
def test_the_removed_board_copy_is_an_unknown_command(proj, capsys, argv):
    """T-570: no alias and no transition message."""
    assert "invalid choice: 'issues'" in usage_error(argv, capsys)
