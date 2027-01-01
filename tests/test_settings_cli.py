import builtins
import getpass
import io
import stat
import sys

import pytest

from koi import cli, config as config_mod, config_secrets, paths, projects
from koi import places


@pytest.fixture
def proj(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("KOI_HOME", str(tmp_path / "koi"))
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    projects.init_project(repo, "demo")
    monkeypatch.chdir(tmp_path)  # outside the repo: commands use -p
    return "demo"


def run(capsys, *argv):
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


def test_help_lists_config(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    assert "\n  set " in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["set", "config", "-h"])
    out = capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["edit", "config", "-h"])
    out += capsys.readouterr().out
    assert "billing.max_parallel" in out and "roles.<role>.model" in out and "project-secrets" in out


def test_get_set_unset(proj, capsys):
    assert run(capsys, "-p", "demo", "get", "config", "billing.max_parallel")[1] == "2\n"
    code, out, _ = run(capsys, "-p", "demo", "set", "config", "billing.max_parallel", "5")
    assert code == 0 and "applies the next time koi starts" in out
    assert config_mod.load("demo").billing.max_parallel == 5
    assert run(capsys, "-p", "demo", "set", "config", "billing.max_parallel", "--default")[0] == 0
    assert config_mod.load("demo").billing.max_parallel == 2
    assert run(capsys, "set", "config", "max_agents_total", "3")[0] == 0  # global key: no project needed
    assert config_mod.load_global().max_agents_total == 3


def test_set_errors_write_nothing(proj, capsys):
    before = paths.project_config("demo").read_text()
    code, _, err = run(capsys, "-p", "demo", "set", "config", "runner.kind", "vm")
    assert code == 1 and "one of docker, local" in err
    code, _, err = run(capsys, "-p", "demo", "set", "config", "nope.key", "1")
    assert code == 1 and "unknown setting" in err
    assert paths.project_config("demo").read_text() == before


def test_live_hint_when_running(proj, capsys, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: 1234)
    out = run(capsys, "-p", "demo", "set", "config", "git.push", "false")[1]
    assert "applies live" in out
    out = run(capsys, "-p", "demo", "set", "config", "runner.kind", "local")[1]
    assert "restart koi to apply" in out


def test_secret_stdin_never_printed(proj, capsys, monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO("ghp_topsecret\n"))
    code, out, err = run(capsys, "-p", "demo", "set", "config", "GITHUB_TOKEN", "--stdin")
    assert code == 0 and "ghp_topsecret" not in out + err
    assert config_secrets.read_dotenv(paths.project_env("demo"))["GITHUB_TOKEN"] == "ghp_topsecret"
    assert stat.S_IMODE(paths.project_env("demo").stat().st_mode) == 0o600
    assert run(capsys, "-p", "demo", "get", "config", "GITHUB_TOKEN")[1] == "set\n"
    out = run(capsys, "-p", "demo", "get", "config")[1]
    assert "ghp_topsecret" not in out and "GITHUB_TOKEN" in out


def test_secret_on_command_line_warns_and_shared_without_p(proj, capsys):
    code, out, err = run(capsys, "set", "config", "ANTHROPIC_API_KEY", "sk-x")
    assert code == 0 and "shell history" in err and "sk-x" not in out + err
    assert config_secrets.read_dotenv(paths.secrets_env())["ANTHROPIC_API_KEY"] == "sk-x"
    assert run(capsys, "get", "config", "ANTHROPIC_API_KEY")[1] == "set\n"
    assert run(capsys, "-p", "demo", "get", "config", "ANTHROPIC_API_KEY")[1] == "not set\n"  # project file


def test_secret_prompt_uses_getpass(proj, capsys, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(getpass, "getpass", lambda p="": "tg-token")
    monkeypatch.setattr(builtins, "input", lambda p="": pytest.fail("secret asked with input()"))
    code, out, err = run(capsys, "set", "config", "GEMINI_API_KEY")
    assert code == 0 and "tg-token" not in out + err
    assert config_secrets.read_dotenv(paths.secrets_env())["GEMINI_API_KEY"] == "tg-token"


def test_missing_value_without_tty_is_usage_error(proj, capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["-p", "demo", "set", "config", "git.push"])
    assert e.value.code == 2
    with pytest.raises(SystemExit) as e:
        cli.main(["set", "config"])
    assert e.value.code == 2
    assert "the following arguments are required: KEY" in capsys.readouterr().err


def test_list_and_group(proj, capsys):
    out = run(capsys, "-p", "demo", "get", "config", "--group", "runner")[1]
    lines = out.splitlines()
    assert lines[0].split() == ["KEY", "VALUE", "DEFAULT", "APPLIES", "ORIGIN"]
    assert any(ln.split()[:3] == ["runner.kind", "docker", "docker"] for ln in lines)
    assert all(ln.startswith(("KEY", "runner.")) for ln in lines)
    assert run(capsys, "-p", "demo", "get", "config", "--group", "bogus")[0] == 2


def test_list_without_project_shows_global(home_only, capsys):
    _, out, err = run(capsys, "get", "config", "--all")
    assert "max_agents_total" in out and "billing.mode" not in out and "pass -p NAME" in err


@pytest.fixture
def home_only(tmp_path, monkeypatch):
    monkeypatch.setenv("KOI_HOME", str(tmp_path / "koi"))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    monkeypatch.chdir(tmp_path)


def test_path(proj, capsys):
    out = run(capsys, "-p", "demo", "get", "config", "--path")[1]
    assert str(paths.project_config("demo")) in out and str(paths.config_backups_dir()) in out
    assert run(capsys, "-p", "demo", "get", "config", "--path", "max_agents_total")[1].strip() == str(paths.global_config())


def _editor(tmp_path, monkeypatch, script: str):
    stub = tmp_path / "editor.sh"
    stub.write_text("#!/bin/sh\n" + script)
    stub.chmod(0o755)
    monkeypatch.setenv("EDITOR", str(stub))
    monkeypatch.delenv("VISUAL", raising=False)


def test_edit_valid(proj, capsys, tmp_path, monkeypatch):
    _editor(tmp_path, monkeypatch, 'sed -i "s/^billing:/billing:\\n  max_parallel: 6/" "$1"\n')
    code, out, _ = run(capsys, "-p", "demo", "edit", "config")
    assert code == 0 and "saved" in out
    assert config_mod.load("demo").billing.max_parallel == 6
    assert len(list(paths.config_backups_dir().iterdir())) == 1


def test_edit_invalid_aborts_without_tty(proj, capsys, tmp_path, monkeypatch):
    before = paths.project_config("demo").read_text()
    _editor(tmp_path, monkeypatch, 'echo "billing: {mode: free}" >> "$1"\n')
    code, _, err = run(capsys, "-p", "demo", "edit", "config")
    assert code == 1 and "billing.mode" in err and "nothing was changed" in err
    assert paths.project_config("demo").read_text() == before


def test_edit_invalid_then_reedit(proj, capsys, tmp_path, monkeypatch):
    marker = tmp_path / "second"
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    answers = iter(["y"])
    monkeypatch.setattr(builtins, "input", lambda p="": next(answers))
    _editor(tmp_path, monkeypatch,
            f'if [ -e "{marker}" ]; then sed -i "s/kind: vm/kind: local/" "$1"; '
            f'else touch "{marker}"; sed -i "s/kind: docker/kind: vm/" "$1"; fi\n')
    code, out, err = run(capsys, "-p", "demo", "edit", "config")
    assert code == 0 and "runner.kind" in err
    assert config_mod.load("demo").runner.kind == "local"


def test_edit_secrets_keeps_mode(proj, capsys, tmp_path, monkeypatch):
    _editor(tmp_path, monkeypatch, 'echo "GITHUB_TOKEN=abc" >> "$1"\n')
    assert run(capsys, "-p", "demo", "edit", "config", "project-secrets")[0] == 0
    assert stat.S_IMODE(paths.project_env("demo").stat().st_mode) == 0o600
    assert config_secrets.read_dotenv(paths.project_env("demo"))["GITHUB_TOKEN"] == "abc"


def test_edit_no_change_and_editor_failure(proj, capsys, tmp_path, monkeypatch):
    _editor(tmp_path, monkeypatch, "exit 0\n")
    assert run(capsys, "-p", "demo", "edit", "config", "global")[1] == "no changes\n"
    _editor(tmp_path, monkeypatch, 'echo "max_parallel: 9" >> "$1"; exit 3\n')
    assert run(capsys, "edit", "config", "global")[0] == 1
    assert not paths.global_config().exists()


def test_interactive_menu(proj, capsys, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    from koi import settings_registry, settings_schema

    groups = list(settings_schema.GROUPS)
    runner = [s.key for s in settings_registry.all_settings("runner")]
    answers = iter([str(groups.index("runner") + 1), str(runner.index("runner.memory") + 1), "1", "8g", "n"])
    monkeypatch.setattr(builtins, "input", lambda p="": next(answers))
    code, out, _ = run(capsys, "-p", "demo", "set", "config")
    assert code == 0 and "memory limit" in out and "current: 4g" in out
    assert config_mod.load("demo").runner.memory == "8g"
    answers = iter([str(groups.index("runner") + 1), str(runner.index("runner.memory") + 1), "2", "n"])
    monkeypatch.setattr(builtins, "input", lambda p="": next(answers))
    assert run(capsys, "-p", "demo", "set", "config")[0] == 0
    assert config_mod.load("demo").runner.memory == "4g"


def test_interactive_secret_hidden(proj, capsys, monkeypatch):
    from koi import settings, settings_registry, settings_schema

    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    groups = list(settings_schema.GROUPS)
    group = settings.find("GEMINI_API_KEY").group
    keys = [s.key for s in settings_registry.all_settings(group)]
    answers = iter([str(groups.index(group) + 1), str(keys.index("GEMINI_API_KEY") + 1), "1", "n"])
    monkeypatch.setattr(builtins, "input", lambda p="": next(answers))
    monkeypatch.setattr(getpass, "getpass", lambda p="": "hidden-tok")
    code, out, err = run(capsys, "set", "config")
    assert code == 0 and "hidden-tok" not in out + err
    assert config_secrets.read_dotenv(paths.secrets_env())["GEMINI_API_KEY"] == "hidden-tok"


def test_show_origin_and_chain(proj, capsys):
    k = "billing.max_parallel"
    run(capsys, "-p", "demo", "set", "config", k, "--default")  # init writes it into the project file
    assert run(capsys, "-p", "demo", "get", "config", k, "--show-origin")[1] == "2\tbuilt-in default\n"
    assert run(capsys, "set", "config", k, "4", "--global")[0] == 0
    assert run(capsys, "-p", "demo", "get", "config", k, "--show-origin")[1] == "4\tmachine-wide\n"
    assert run(capsys, "-p", "demo", "get", "config", k)[1] == "4\n"
    assert run(capsys, "set", "config", k, "6", "--project", "demo")[0] == 0
    assert run(capsys, "-p", "demo", "get", "config", k, "--show-origin")[1] == "6\tproject\n"
    assert run(capsys, "-p", "demo", "set", "config", k, "--default")[0] == 0
    assert run(capsys, "-p", "demo", "get", "config", k, "--show-origin")[1] == "4\tmachine-wide\n"
    assert run(capsys, "set", "config", k, "--default", "--global")[0] == 0
    assert run(capsys, "-p", "demo", "get", "config", k, "--show-origin")[1] == "2\tbuilt-in default\n"


def test_default_is_project_of_cwd(proj, capsys, repo, monkeypatch):
    monkeypatch.chdir(repo)
    assert run(capsys, "set", "config", "billing.max_parallel", "3")[0] == 0
    assert run(capsys, "get", "config", "billing.max_parallel", "--show-origin")[1] == "3\tproject\n"
    assert config_mod.load("demo").billing.max_parallel == 3
    assert run(capsys, "set", "config", "max_agents_total", "5")[0] == 0
    assert config_mod.load("demo").billing.max_parallel == 3


def test_no_project_is_a_clear_error(proj, capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["-p", "nope", "set", "config", "billing.max_parallel", "3"])
    assert "no project named" in str(e.value)


def test_global_errors_and_list_origin(proj, capsys):
    code, _, err = run(capsys, "set", "config", "runner.kind", "local", "--global")
    assert code == 1 and "per project only" in err
    code, _, err = run(capsys, "-p", "demo", "set", "config", "git.push", "false", "--global")
    assert code == 1 and "cannot be used together" in err
    run(capsys, "-p", "demo", "set", "config", "git.push", "--default")
    run(capsys, "set", "config", "git.push", "false", "--global")
    out = run(capsys, "-p", "demo", "get", "config", "--all")[1]
    assert "ORIGIN" in out
    line = next(l for l in out.splitlines() if l.startswith("git.push "))
    assert line.rstrip().endswith("machine-wide")


def test_show_origin_secret_never_prints_value(proj, capsys, monkeypatch):
    from koi import settings_registry
    key = next(s.key for s in settings_registry.all_settings() if s.secret and s.scope == "secret_shared")
    monkeypatch.setattr(sys, "stdin", io.StringIO("sekrit-value\n"))
    assert run(capsys, "set", "config", key, "--stdin", "--global")[0] == 0
    code, out, _ = run(capsys, "-p", "demo", "get", "config", key, "--show-origin")
    assert out == "set\tmachine-wide\n" and "sekrit" not in out


def test_list_groups_by_place(proj, capsys):
    out = run(capsys, "-p", "demo", "get", "config", "-a")[1]
    heads = [places.heading(p) for p in places.PLACES]
    assert [ln for ln in out.splitlines() if ln in heads] == heads
    assert f"{places.heading('rules')}\n{places.EMPTY_NOTE['rules']}\n" in out


def test_list_one_place(proj, capsys):
    out = run(capsys, "-p", "demo", "get", "config", "--place", "commands")[1]
    lines = out.splitlines()
    assert lines[0] == places.heading("commands")
    assert [ln.split()[0] for ln in lines[2:]] == ["commands.verify", "commands.deploy"]
    code, _, err = run(capsys, "-p", "demo", "get", "config", "--place", "bogus")
    assert code == 2 and all(p in err for p in places.PLACES)
