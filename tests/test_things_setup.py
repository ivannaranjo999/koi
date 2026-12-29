"""`koi get` and `koi describe` for what a person sets up (T-608): every output format, and never a secret."""
import json
import sys

import pytest
import yaml

from koi import cli, config as config_mod, devices, mcp_probe, paths, projects
from koi.things import setup

SECRET = "zq7-hidden-value-93f1"
KEYS = {"project": "name", "config": "key", "workflow": "id", "role": "name", "rule": "name", "skill": "name", "mcp": "name",
        "device": "id"}


@pytest.fixture
def proj(repo, monkeypatch):
    """A project with a rule, a device, a server whose secret is set and secrets at both levels."""
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr(mcp_probe, "probe", lambda server, **kw: mcp_probe.ProbeResult(
        server=server.name, status="ok", latency_ms=5, tools=["look"], checked_at="2026-01-01T00:00:00+00:00"))
    projects.init_project(repo, "demo")
    monkeypatch.chdir(repo)
    paths.secrets_env().parent.mkdir(parents=True, exist_ok=True)
    paths.secrets_env().write_text(f"ANTHROPIC_API_KEY={SECRET}\n")
    paths.project_env("demo").write_text(f"GITHUB_TOKEN={SECRET}\nDOCS_KEY={SECRET}\n")
    assert cli.main(["rule", "add", "one-pond", "All fish live in one pond."]) == 0
    assert cli.main(["mcp", "add", "docs", "--url", "https://docs.example/mcp", "--secret-header", "Authorization=DOCS_KEY",
                     "--env", "MODE=fast", "-p", "demo"]) in (0, 1)
    devices.redeem(devices.new_pairing_code(), "phone")
    return config_mod.load("demo")


def koi(capsys, *argv, code=0) -> str:
    """stdout; no output of any command here may show the secret."""
    capsys.readouterr()
    assert cli.main(["--no-input", *argv]) == code
    out, err = capsys.readouterr()
    assert SECRET not in out + err, argv
    return out


@pytest.mark.parametrize("inside", [False, True])
@pytest.mark.parametrize("thing", setup.THINGS, ids=lambda t: t.name)
def test_every_thing_answers_in_every_format(proj, capsys, monkeypatch, thing, inside):
    if inside:
        monkeypatch.setenv("KOI_KAI", "1")
    assert koi(capsys, "get", thing.plural)
    data = json.loads(koi(capsys, "get", thing.plural, "-o", "json"))
    assert data and yaml.safe_load(koi(capsys, "get", thing.plural, "-o", "yaml")) == data
    rows = data if isinstance(data, list) else data["workflow"] if isinstance(data.get("workflow"), list) else data["stages"]
    assert koi(capsys, "get", thing.plural, "-o", "id").split() == [str(r[KEYS[thing.name]]) for r in rows]


def test_a_secret_only_says_whether_it_is_set(proj, capsys):
    for key in ("ANTHROPIC_API_KEY", "GITHUB_TOKEN"):
        assert koi(capsys, "get", "config", key, "-p", "demo", "--show-origin").startswith("set\t")
        for fmt in ("json", "yaml"):
            row = yaml.safe_load(koi(capsys, "get", "config", key, "-o", fmt))
            assert (row["value"], row["default"], row["secret"]) == ("set", None, True)
        assert "Value:" in koi(capsys, "describe", "config", key)
    rows = {r["key"]: r for r in json.loads(koi(capsys, "get", "config", "-a", "-o", "json"))}
    assert rows["ANTHROPIC_API_KEY"]["value"] == "set" and rows["GEMINI_API_KEY"]["value"] == "not set"
    koi(capsys, "get", "config", "-a")


def test_a_server_never_shows_a_value(proj, capsys):
    row = json.loads(koi(capsys, "get", "mcp", "docs", "-o", "json"))
    assert row["secrets"] == {"DOCS_KEY": "set"} and row["env"] == ["MODE"] and row["health"]["status"] == "ok"
    data = yaml.safe_load(koi(capsys, "describe", "mcp", "docs", "-o", "yaml"))
    assert data["definitions"] == [row] and data["servers"] == []
    out = koi(capsys, "describe", "mcp", "docs")
    assert "DOCS_KEY: set" in out and "MODE" in out and "fast" not in out
    # a token typed into an address by mistake
    cli.main(["mcp", "edit", "docs", "--url", f"https://docs.example/mcp?token={SECRET}", "-p", "demo"])
    for argv in (["get", "mcp"], ["get", "mcp", "-o", "json"], ["describe", "mcp"], ["describe", "mcp", "-o", "yaml"]):
        koi(capsys, *argv)
    assert koi(capsys, "get", "mcp", "nope", code=1) == koi(capsys, "describe", "mcp", "nope", code=1) == ""


def test_devices_show_no_token(proj, capsys):
    raw = json.dumps(json.loads(paths.devices_file().read_text())["devices"])
    [row] = json.loads(koi(capsys, "get", "devices", "-o", "json"))
    assert set(row) == {"id", "name", "created", "last_seen", "expires"} and row["name"] == "phone"
    assert row["expires"].endswith("+00:00") and "hash" in raw


def test_what_get_prints_is_input_for_set(proj, capsys, tmp_path):
    for get, change in ((["get", "workflow", "-o", "yaml"], ["workflow", "set"]),
                        (["get", "role", "reviewer"], ["role", "set", "reviewer"])):
        text = koi(capsys, *get)
        (tmp_path / "in").write_text(text)
        koi(capsys, *change, "--from", str(tmp_path / "in"))
        assert koi(capsys, *get) == text


def test_describe_says_where_it_comes_from(proj, capsys):
    out = koi(capsys, "describe", "config", "tick_seconds")
    assert "built-in default" in out and "What it does:" in out and "Default:" in out
    out = koi(capsys, "describe", "role", "reviewer")
    assert "the built-in prompt" in out and "DIFFERENCE FROM THE BUILT-IN" in out.upper()
    out = koi(capsys, "describe", "skill", "frontend-design")
    assert "SKILL.md" in out and "Used by:" in out and "none recorded in the last" in out
    assert "All fish" in koi(capsys, "get", "rule", "one-pond")


def test_options_that_do_not_fit_are_usage_errors(proj, capsys):
    for argv in (["get", "config", "git.push", "-a"], ["get", "config", "--path", "-a"], ["get", "config", "--global"]):
        with pytest.raises(SystemExit) as e:
            cli.main(argv)
        assert e.value.code == 2


@pytest.mark.parametrize("group", ["project", "config", "workflow", "role", "rule", "skill", "mcp", "dash"])
def test_a_group_has_only_verbs_that_change(group, capsys):
    """Reading has one spelling: the verbs of the table."""
    from koi.commands import cli_help

    with pytest.raises(SystemExit) as e:
        cli.main([group, "get"])
    assert e.value.code == 2 and "invalid choice: 'get'" in capsys.readouterr().err
    assert "list" not in cli_help.VERB_ALIASES
