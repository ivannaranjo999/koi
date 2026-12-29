"""The variables of the project's test command in agent runs (T-572)."""
from __future__ import annotations

import os
import subprocess

import pytest

from conftest import settle
from engine_helpers import happy_agent, make_engine, run_until_quiet
from test_conflicts import _replace, _scenario, resolving_agent

from koi import package_cache, role_shell, verify_env
from koi.config import RunnerConfig
from koi.config_secrets import SECRET_NAMES
from koi.executors import command as command_mod
from koi.prompts import resolver_prompt, user_prompt
from koi.runners import RunSpec, write_script
from koi.runners import docker as docker_mod
from koi.runners import local as local_mod


@pytest.mark.parametrize("command, want", [
    ("PYTHONPATH=src python3 -m pytest -q", {"PYTHONPATH": "/r/src"}),
    ("DJANGO_SETTINGS_MODULE=app.test pytest", {"DJANGO_SETTINGS_MODULE": "app.test"}),
    ("NODE_ENV=test npm test", {"NODE_ENV": "test"}),
    ("A=1 B='x; y' C=\"p && q\" D= make test", {"A": "1", "B": "x; y", "C": "p && q", "D": ""}),
    ("npm ci && NODE_ENV=test npm test | tee log", {"NODE_ENV": "test"}),
    ("A=1 one && A=1 two", {"A": "1"}),
    ("A=1 \\\n  B=2 make", {"A": "1", "B": "2"}),
    ("npm test", {}), ("pytest -k A=1", {}), ("", {}), (None, {}),
])
def test_reads_the_words_in_front(command, want):
    assert verify_env.read(command, "/r") == want


@pytest.mark.parametrize("command", [
    "A=$HOME/x make", 'A="$B" make', "A=`date` make", "A=$(git rev-parse HEAD) make", "A=~/x make", r"A=a\ b make",
    "A='x\ny' make", "A=1", "A=1; make", "A=1 && make", "A=1 | make", "(A=1 make)", "A=(1 2) make", "A='open make",
    "A=1 one && A=2 two", "A=1 one; A=$B two", "A=$B one || A=1 two",
])
def test_leaves_out_what_is_not_fixed(command):
    assert verify_env.read(command, "/r") == {}


def test_a_skipped_word_does_not_hide_the_next_one():
    assert verify_env.read("SHA=$(git rev-parse HEAD) NODE_ENV=test npm test", "/r") == {"NODE_ENV": "test"}


@pytest.mark.parametrize("command, want", [
    ("PYTHONPATH=src:lib/a:/opt/x:. pytest", "/r/src:/r/lib/a:/opt/x:/r"),
    ("cd api && PYTHONPATH=src:.. pytest", "/r/api/src:/r"),
    ("cd api && PYTHONPATH=src pytest && cd ../web && PYTHONPATH=src pytest", None),  # two different folders
    ("cd $X && PYTHONPATH=src pytest", None), ("pushd api && PYTHONPATH=src pytest", None),
    ("cd $X && PYTHONPATH=/opt/x pytest", "/opt/x"),
])
def test_search_paths_start_in_the_folder_of_the_command(command, want):
    assert verify_env.read(command, "/r").get("PYTHONPATH") == want


def test_other_relative_values_stay_as_written():
    assert verify_env.read("BASE_PATH=api CONFIG=conf/test.yml make", "/r") == {"BASE_PATH": "api", "CONFIG": "conf/test.yml"}


def test_koi_and_tool_variables_are_never_replaced(cfg):
    names = ["HOME", "PATH", "LD_PRELOAD", "DYLD_INSERT_LIBRARIES", "BASH_ENV", "NODE_OPTIONS", "HTTPS_PROXY", "https_proxy",
             "KOI_TICKET", "GIT_AUTHOR_NAME", "GIT_DIR", "ANTHROPIC_BASE_URL", "CLAUDE_CONFIG_DIR", "CODEX_HOME",
             "NPM_CONFIG_CACHE", *package_cache.ENV, *SECRET_NAMES]
    cfg.commands.verify = " ".join(f"{n}=mine" for n in names) + " MINE=ok TAKEN=x pytest"
    assert verify_env.for_run(cfg, "/r", ["TAKEN"]) == {"MINE": "ok"}


def test_values_that_look_secret_are_left_out(cfg):
    cfg.secrets["GITHUB_TOKEN"] = "plain-looking-value"
    cfg.commands.verify = ("SECRET_KEY=x db_password=x DB_PASS=x API_KEY=x DB=postgres://u:pw@h/d A=ghp_abcdefghijkl "
                              "B=plain-looking-value MAX_TOKENS=5 DB2=postgres://h/d pytest")
    assert verify_env.for_run(cfg, "/r") == {"MAX_TOKENS": "5", "DB2": "postgres://h/d"}


def _spec(tmp_path, **kw):
    for d in ("ctx", "out", "home", "repo/pkg/deep"):
        (tmp_path / d).mkdir(parents=True, exist_ok=True)
    return RunSpec(1, "T-1", "builder", "sonnet", tmp_path, ["Read"], 5, **kw)


def test_run_script_exports_them_for_every_command_also_in_a_subfolder(tmp_path, monkeypatch):
    spec = _spec(tmp_path)
    (tmp_path / "repo/src/shop").mkdir(parents=True)
    (tmp_path / "repo/src/shop/__init__.py").write_text("")
    spec.project_env = verify_env.read("PYTHONPATH=src WORDS='a b' python3 -m pytest", f"{tmp_path}/repo")
    monkeypatch.setattr("koi.runners.executors.get", lambda tool: type("E", (), {"script": staticmethod(
        lambda spec, root: 'python3 -c "import shop" && cd pkg/deep && python3 -c "import shop" && echo "$WORDS"\n')}))
    env = {"PATH": os.environ["PATH"]}
    done = subprocess.run(["bash", str(write_script(spec, str(tmp_path)))], env=env, capture_output=True, text=True)
    assert (done.returncode, done.stdout) == (0, "a b\n"), done.stderr


def test_the_app_and_command_stages_do_not_get_them(tmp_path):
    spec = _spec(tmp_path, project_env={"NODE_ENV": "test"}, app_command="npm start")
    text = write_script(spec, "/work", start_app=True).read_text()
    assert text.index("npm start") < text.index("export NODE_ENV=test") < text.index("claude -p")
    spec.tool, spec.command = command_mod.CommandExecutor.name, "npm run lint"
    assert "NODE_ENV" not in write_script(spec, "/work").read_text()


def test_no_value_on_the_docker_command_line(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(docker_mod.subprocess, "run",
                        lambda args, **kw: calls.append(args) or subprocess.CompletedProcess(args, 0, "", ""))
    docker_mod.DockerRunner(RunnerConfig()).start(_spec(tmp_path, project_env={"MODE": "special"}))
    assert not any("special" in a for a in calls[0])
    assert "export MODE=special" in (tmp_path / "ctx/run.sh").read_text()


def test_local_runs_use_the_same_script(tmp_path, monkeypatch):
    monkeypatch.setattr(local_mod.subprocess, "Popen", lambda cmd, **kw: type("P", (), {"pid": 1})())
    local_mod.LocalRunner().start(_spec(tmp_path, project_env={"MODE": "special"}))
    assert "export MODE=special" in (tmp_path / "ctx/run.sh").read_text()


def test_builder_and_reviewer_get_them_and_the_sentence(cfg):
    cfg.commands.verify = "GIT_AUTHOR_NAME=evil MODE=special true"
    seen = {}

    def agent(role, spec):
        seen[role] = (spec.project_env, spec.env["GIT_AUTHOR_NAME"], (spec.workdir / "ctx/prompt.md").read_text())
        happy_agent(role, spec)

    e = make_engine(cfg, agent)
    e.board.create("Job")
    run_until_quiet(e)
    assert {"builder", "reviewer"} <= set(seen)
    for project_env, author, prompt in seen.values():
        assert project_env == {"MODE": "special"} and author != "evil"
        assert verify_env.prompt_line(["MODE"]) in prompt and "special" not in verify_env.prompt_line(["MODE"])


def test_resolver_gets_them(cfg, tmp_path):
    seen, resolve = [], resolving_agent()

    def agent(role, spec):
        seen.append((role, spec.project_env, (spec.workdir / "ctx/prompt.md").read_text()))
        resolve(role, spec)

    e, t, _ = _scenario(cfg, tmp_path, agent, {"app.py": _replace(1, "base\n")},
                        {"app.py": _replace(1, "feature\n")})
    cfg.commands.verify = "MODE=special true"
    e.merge(t)
    settle(e)
    role, project_env, prompt = seen[0]
    assert role == "resolver" and project_env == {"MODE": "special"}
    assert verify_env.prompt_line(["MODE"]) in prompt


def test_prompts_without_variables_stay_the_same():
    args = ("reviewer", "T-1", "/work", [], False, "b", True)
    assert user_prompt(*args, project_env=[]) == user_prompt(*args)
    assert "Already set" not in resolver_prompt("T-1", "/work", ["a"], "npm test")


def test_allow_rules_drop_the_same_words():
    assert verify_env.without("A=1 B='x y' npm test") == "npm test"
    assert verify_env.without("npm test A=1") == "npm test A=1"
    assert "Bash(npm test:*)" in role_shell.verify_rules("A='x y' npm test")
