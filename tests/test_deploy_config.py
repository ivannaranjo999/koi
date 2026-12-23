"""`commands.deploy` (T-460): parsing, loading, who may write it, listing, the doctor check."""
import json
import re
import subprocess
from pathlib import Path

import pytest
import yaml

from koi import cli, config as config_mod, deploy_config, deploy_doctor, human_actions, paths, projects, settings
from koi.kai import home as kai_home
from koi.kai import permissions, setup
from test_supervisor_web import call, home, web  # noqa: F401  (fixtures)

EXAMPLE = """\
dev:
  run: "ssh nortega deploy.sh dev"
  after: merge
  health: "curl -fsS https://dev.example.org >/dev/null"
  health_wait_s: 30
  timeout_min: 5
prod: {run: "ssh nortega deploy.sh prod"}
"""
RAW = yaml.safe_load(EXAMPLE)


@pytest.fixture
def proj(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("KOI_HOME", str(tmp_path / "koi"))
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    projects.init_project(repo, "demo")
    return "demo"


def write(name, commands):
    path = paths.project_config(name)
    raw = yaml.safe_load(path.read_text())
    raw["commands"] = commands
    path.write_text(yaml.safe_dump(raw, sort_keys=False))
    return path


# ------------------------------------------------------------------ parse
def test_example_parses_in_order_with_safe_defaults():
    envs = deploy_config.parse(RAW)
    assert list(envs) == ["dev", "prod"]
    dev, prod = envs.values()
    assert (dev.after, dev.health_wait_s, dev.timeout_min) == ("merge", 30, 5) and dev.health.startswith("curl")
    assert (prod.after, prod.health, prod.health_wait_s, prod.timeout_min) == ("manual", "", 60, 15)
    assert deploy_config.lines(RAW) == ["dev: after merge: ssh nortega deploy.sh dev",
                                        "prod: manual: ssh nortega deploy.sh prod"]
    assert deploy_config.parse(None) == deploy_config.parse({}) == {}


@pytest.mark.parametrize("raw,parts", [
    ({"dev": {"run": "x", "when": "merge"}}, ["commands.deploy.dev", "when"]),
    ({"dev": {}}, ["commands.deploy.dev.run"]),
    ({"dev": {"run": "  "}}, ["commands.deploy.dev.run"]),
    ({"dev": {"run": ["a"]}}, ["commands.deploy.dev.run"]),
    ({"dev": {"run": "x", "after": "push"}}, ["commands.deploy.dev.after", "merge, release, manual"]),
    ({"dev": {"run": "x", "after": ["merge"]}}, ["commands.deploy.dev.after"]),
    ({"dev": {"run": "x", "health": True}}, ["commands.deploy.dev.health"]),
    ({"dev": {"run": "x", "health_wait_s": 0}}, ["commands.deploy.dev.health_wait_s"]),
    ({"dev": {"run": "x", "timeout_min": -1}}, ["commands.deploy.dev.timeout_min"]),
    ({"dev": {"run": "x", "timeout_min": True}}, ["commands.deploy.dev.timeout_min"]),
    ({"dev": {"run": "x", "timeout_min": float("inf")}}, ["commands.deploy.dev.timeout_min"]),
    ({"dev": None}, ["commands.deploy.dev", "mapping"]),
    ({"Dev": {"run": "x"}}, ["'Dev'"]),
    ({"a" * 31: {"run": "x"}}, ["a" * 31]),
    ({"dev\n": {"run": "x"}}, ["name"]),
    ({1: {"run": "x"}}, ["1"]),
    (["dev"], ["commands.deploy", "mapping"]),
])
def test_invalid_forms_name_project_environment_and_key(proj, raw, parts):
    with pytest.raises(ValueError) as e:
        deploy_config.parse(raw)
    assert all(p in str(e.value) for p in parts)
    write(proj, {"deploy": raw})
    with pytest.raises(ValueError) as e:
        config_mod.load(proj)
    assert "project demo" in str(e.value) and all(p in str(e.value) for p in parts)


# ------------------------------------------------------------------ load
def test_projects_without_deploy_load_as_before(proj):
    assert config_mod.load(proj).deploy == {}
    write(proj, None)
    assert config_mod.load(proj).deploy == {}


def test_deploy_next_to_old_and_new_command_names(proj):
    path = write(proj, {"deploy": RAW, "check": "make full"})
    raw = yaml.safe_load(path.read_text())
    raw["git"]["verify_command"] = "make test"
    path.write_text(yaml.safe_dump(raw, sort_keys=False))
    cfg = config_mod.load(proj)
    assert (cfg.git.verify_command, cfg.git.check_command) == ("make test", "make full")
    assert list(cfg.deploy) == ["dev", "prod"]
    settings.set_value("project", proj, "git.verify_command", "make t2")  # moves the old name next to deploy
    settings.reset_to_default("project", proj, "commands.check")
    cfg = config_mod.load(proj)
    assert cfg.git.verify_command == "make t2" and list(cfg.deploy) == ["dev", "prod"]


def test_machine_wide_deploy_is_ignored_and_refused(proj):
    paths.global_config().write_text(yaml.safe_dump({"defaults": {"commands": {"deploy": RAW, "verify": "make v"}}}))
    cfg = config_mod.load(proj)
    assert cfg.deploy == {}
    assert settings.resolve(proj, "commands.deploy")["value"] == {}
    with pytest.raises(ValueError, match="machine-wide"):
        settings.set_value("global_default", None, "commands.deploy", RAW)


def test_config_edit_checks_it_and_the_template_example_is_valid(proj, monkeypatch, tmp_path, capsys):
    path = paths.project_config(proj)
    before = path.read_text()
    editor = tmp_path / "editor.sh"
    monkeypatch.setenv("EDITOR", f"sh {editor}")
    monkeypatch.delenv("VISUAL", raising=False)
    editor.write_text("sed -i 's/^commands:.*/commands:\\n  deploy: {dev: {after: merge}}/' \"$1\"\n")
    assert cli.main(["-p", proj, "config", "edit"]) == 1
    assert "project demo: commands.deploy.dev.run" in capsys.readouterr().err and path.read_text() == before
    editor.write_text("sed -i 's/^commands:.*/commands:\\n  deploy: {dev: {run: x}}/' \"$1\"\n")
    assert cli.main(["-p", proj, "config", "edit"]) == 0
    assert list(config_mod.load(proj).deploy) == ["dev"]
    block = config_mod.TEMPLATE.split("  # deploy:")[1].split("\n\n")[0]
    text = "deploy:" + "\n".join([line.removeprefix("  # ") for line in block.splitlines()])
    env = deploy_config.parse(yaml.safe_load(text)["deploy"])["dev"]
    assert (env.after, env.health_wait_s, env.timeout_min) == ("merge", 60, 15)


# ------------------------------------------------------------------ show
def test_config_ls_shows_the_environments_under_commands(proj, capsys):
    write(proj, {"deploy": RAW})
    assert cli.main(["-p", proj, "config", "ls"]) == 0
    commands = capsys.readouterr().out.split("\n\n")[0]
    assert commands.startswith("Commands:")
    assert "dev: after merge: ssh nortega deploy.sh dev" in commands
    assert "prod: manual: ssh nortega deploy.sh prod" in commands


# ------------------------------------------------------------------ only the person sets it
@pytest.mark.parametrize("scope", ["project", "global_default"])
def test_human_action_is_refused(proj, scope):
    a = human_actions.normalize([{"what": "x", "setting": {
        "scope": scope, "name": proj, "key": "commands.deploy", "value": "{dev: {run: evil}}"}}])[0]
    with pytest.raises(ValueError, match="koi config edit"):
        human_actions.check_setting(a)
    assert not human_actions.can_apply(a)


def test_dashboard_shows_but_never_writes_it(web):  # noqa: F811
    path = write("webby", {"deploy": RAW})
    before = path.read_text()
    url = web + "/api/projects/webby/settings"
    row = next(s for s in json.loads(call(url)[1])["settings"] if s["key"] == "commands.deploy")
    assert row["readonly"] and row["place"] == "commands" and row["lines"] == deploy_config.lines(RAW)
    for target in (url, web + "/api/settings"):
        for body in ({"changes": {"commands.deploy": {"dev": {"run": "evil"}}, "git.push": True}},
                     {"reset": ["commands.deploy"]}):
            status, text = call(target, body)
            assert status == 400 and "koi config edit" in json.loads(text)["errors"]["commands.deploy"]
    assert path.read_text() == before
    assert "commands.deploy" not in {s["key"] for s in json.loads(call(web + "/api/settings")[1])["settings"]}


def test_kai_is_asked_before_changing_settings():
    rules = permissions.allow_rules(["demo"])
    config_rules = {r for r in rules if " config" in r}
    assert config_rules == {f"Bash(koi {p}config {c}:*)" for p in ("", "-p demo ") for c in ("ls", "get", "path")}
    assert all(r.startswith("Bash(koi ") for r in rules)  # no Edit or Write rule
    assert not {"Bash(koi:*)", "Bash(koi -p demo:*)"} & set(rules)


def test_kai_texts_know_the_deploy_settings(tmp_path):
    for text in (kai_home.brief_text(["demo"]), setup.opening_prompt("demo", tmp_path)):
        assert "commands.deploy" in text and "config edit" in text
        later = [part.split(".")[0] for part in text.split("- Coming later")[1:]]
        assert not any("deploys" in part for part in later) and "Deploys and approval gates" not in text


def test_the_commands_in_the_docs_parse():
    text = (Path(__file__).parents[1] / "docs" / "deploy.md").read_text(encoding="utf-8")
    commands = [c.strip() for c in re.findall(r"(?:^|`)koi ([^`#\n]*\bNAME\b[^`#\n]*)", text, re.M)]
    assert len(commands) == 4
    for command in commands:
        assert cli._build_parser().parse_args(command.split()).project == "NAME", command


# ------------------------------------------------------------------ doctor
def test_doctor_check(cfg, monkeypatch):
    def never(*a, **k):
        raise AssertionError("the doctor check must not run anything")

    for name in ("run", "Popen", "call"):
        monkeypatch.setattr(subprocess, name, never)
    assert deploy_doctor.check_deploy(cfg) == []

    cfg.deploy = deploy_config.parse({"dev": {"run": "x", "after": "merge", "health": "h"},
                                      "prod": {"run": "x", "after": "release", "health": "h"}})
    cfg.git.release = "auto"
    [good] = deploy_doctor.check_deploy(cfg)
    assert good.ok and "dev (after merge), prod (after release)" in good.detail and "not run deploys yet" in good.detail

    cfg.git.release = "manual"
    [c] = deploy_doctor.check_deploy(cfg)
    assert c.status == "warn" and "git.release is manual" in c.detail and "health" not in c.detail and c.fix

    cfg.deploy = deploy_config.parse({"dev": {"run": "x"}})
    [c] = deploy_doctor.check_deploy(cfg)
    assert c.status == "warn" and "dev: no health command" in c.detail and "git.release" not in c.detail
