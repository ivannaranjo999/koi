"""Which AI tool a new project gets (T-500). `which` and the server probe are always fakes."""
import builtins
import shutil
import sys

import pytest

from koi import cli, config as config_mod, detect, executors, first_tool, paths, projects, settings, tool_doctor
from koi.doctor import Check

URL = "http://localhost:11434/v1"


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr("koi.doctor.run_checks", lambda cfg: [Check("repo", True, "x")])
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)


@pytest.fixture
def machine(monkeypatch):
    """Call it with the CLIs on PATH and the models a local server lists (None = no server)."""
    def have(*clis, models=None):
        def probe(url):
            if models is None:
                raise OSError("refused")
            return models
        monkeypatch.setattr(first_tool, "_which", lambda b: f"/bin/{b}" if b in clis else None)
        monkeypatch.setattr(first_tool, "_probe", probe)
    return have


@pytest.fixture
def terminal(monkeypatch):
    """A terminal; returns (answers to give, questions asked). Without answers left, Enter."""
    answers, asked = [], []

    def read(shown=""):
        asked.append(shown)
        return answers.pop(0) if answers else ""

    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(builtins, "input", read)
    return answers, asked


def set_global(text):
    paths.global_config().parent.mkdir(parents=True, exist_ok=True)
    paths.global_config().write_text(text)


def tool_questions(asked):
    return [q for q in asked if q.startswith("AI tool")]


# ------------------------------------------------------------------ detection and default
def test_choices_are_the_project_executors():
    assert first_tool.choices() == executors.project_names()


@pytest.mark.parametrize("clis, models, found, default", [
    ((), None, [], "claude"),
    (("claude",), None, ["claude"], "claude"),
    (("codex",), None, ["codex"], "codex"),
    (("copilot",), None, ["copilot"], "copilot"),
    (("claude", "codex"), ["m"], ["claude", "codex", "local-ai"], "claude"),
    ((), [], ["local-ai"], "local-ai"),
    (("gemini",), None, ["gemini"], "gemini"),
    (("toolx",), None, [], "claude"),
])
def test_detected_and_default(machine, clis, models, found, default):
    machine(*clis, models=models)
    assert first_tool.detected() == found
    assert first_tool.default(found) == default
    assert first_tool.default(found, "codex") == "codex"


def test_the_probe_is_short(monkeypatch):
    seen = []
    monkeypatch.undo()  # the real _probe, with a fake below it
    monkeypatch.setattr(first_tool.local_probe, "list_models", lambda url, key=None, timeout=99: seen.append(timeout) or [])
    first_tool._probe(URL)
    assert seen[0] <= 1


@pytest.mark.parametrize("clis, default", [(("toolx",), None), (("toolx", "codex"), "codex")])
def test_detect_never_proposes_a_tool_koi_cannot_run(repo, monkeypatch, clis, default):
    monkeypatch.setattr(detect, "AI_CLIS", ("toolx", *detect.AI_CLIS))
    d = detect.detect(repo, which=lambda n: n if n in clis else None)
    assert d.default_tool == default and "toolx" in d.ai_clis
    line = next(ln for ln in detect.summary_lines(d) if ln.startswith("AI CLIs"))
    assert "toolx" in line and "default toolx" not in line


# ------------------------------------------------------------------ the question
def test_ask_repeats_until_known(capsys):
    answers, asked = iter(["toolx", " Codex "]), []
    assert first_tool.ask(["claude"], "claude", lambda p: asked.append(p) or next(answers)) == "codex"
    assert "found here: claude" in asked[0] and asked[0].endswith("[claude]: ")
    assert "please answer one of" in capsys.readouterr().out


def test_enter_accepts_the_detected_tool(repo, machine, terminal):
    machine("codex")
    assert cli.main(["create", "project", "--repo", str(repo)]) == 0
    assert len(tool_questions(terminal[1])) == 1 and "[codex]" in terminal[1][0]
    assert config_mod.load("repo").tool == "codex"


@pytest.mark.parametrize("argv", [["create", "project", "--repo", "{repo}"], ["init", "{repo}"], ["create", "project", "fresh"]])
@pytest.mark.parametrize("flags", [["--tool", "codex"], ["--yes"]])
def test_flag_and_yes_skip_the_question(repo, machine, terminal, tmp_path, argv, flags):
    set_global(f"projects_root: {tmp_path / 'root'}\n")
    machine("codex")
    assert cli.main([*(a.format(repo=repo) for a in argv), *flags]) == 0
    assert tool_questions(terminal[1]) == []
    assert config_mod.load(config_mod.projects()[0]).tool == "codex"


def test_project_new_asks(machine, terminal, tmp_path, capsys):
    set_global(f"projects_root: {tmp_path / 'root'}\n")
    machine("claude", "codex")
    terminal[0].append("codex")
    assert cli.main(["create", "project", "fresh"]) == 0
    assert len(terminal[1]) == 1 and config_mod.load("fresh").tool == "codex"
    assert "AI tool codex" in capsys.readouterr().out


# ------------------------------------------------------------------ without a question
@pytest.mark.parametrize("clis, tool", [((), "claude"), (("codex",), "codex"), (("claude", "codex"), "claude")])
def test_yes_takes_the_default(repo, machine, clis, tool):
    machine(*clis)
    assert cli.main(["init", str(repo), "--yes"]) == 0
    assert f"\ntool: {tool} " in paths.project_config("repo").read_text()
    assert config_mod.load("repo").tool == tool


@pytest.mark.parametrize("argv", [["init", "{repo}"], ["create", "project", "--repo", "{repo}"], ["create", "project", "x"]])
def test_an_unknown_tool_creates_nothing(repo, tmp_path, capsys, argv):
    set_global(f"projects_root: {tmp_path / 'root'}\n")
    with pytest.raises(SystemExit) as e:
        cli.main([*(a.format(repo=repo) for a in argv), "--tool", "toolx"])
    err = capsys.readouterr().err
    assert e.value.code == 2 and all(n in err for n in first_tool.choices())
    assert config_mod.projects() == [] and not (tmp_path / "root").exists()


def test_the_functions_refuse_an_unknown_tool_too(repo, tmp_path):
    with pytest.raises(projects.ProjectError, match="codex"):
        projects.init_project(repo, tool="toolx")
    with pytest.raises(projects.ProjectError, match="codex"):
        projects.new_project("x", root=tmp_path / "root", tool="toolx")
    assert config_mod.projects() == [] and not (tmp_path / "root").exists()


# ------------------------------------------------------------------ local-ai
@pytest.mark.parametrize("argv", [["init", "{repo}"], ["create", "project", "--repo", "{repo}"], ["create", "project", "x"]])
@pytest.mark.parametrize("flags, says", [
    ([], "--local-model"), (["--local-model", "m", "--local-url", "ftp://x"], "http://"),
    (["--local-model", "m", "--local-url", "http://me:pw@x/v1"], "KOI_LOCAL_API_KEY")])
def test_local_ai_errors_create_nothing(repo, tmp_path, capsys, argv, flags, says):
    set_global(f"projects_root: {tmp_path / 'root'}\n")
    assert cli.main([*(a.format(repo=repo) for a in argv), "--tool", "local-ai", *flags]) == 1
    err = capsys.readouterr().err
    assert says in err and "me:pw" not in err
    assert config_mod.projects() == [] and not (tmp_path / "root").exists()


@pytest.mark.parametrize("model", ["qwen2.5-coder:14b", "a: b #c", "{x}", "ñ🐟", "yes", '"q"'])
def test_local_ai_with_flags_loads(repo, model):
    assert cli.main(["init", str(repo), "--yes", "--tool", "local-ai", "--local-model", model,
                     "--local-url", "http://box:8080/v1"]) == 0
    cfg = config_mod.load("repo")
    assert (cfg.tool, cfg.local.model, cfg.local.base_url) == ("local-ai", model, "http://box:8080/v1")
    settings.set_value("project", "repo", "local.model", "other")  # still a file the settings editor can change
    assert config_mod.load("repo").local.model == "other"


def test_a_local_flag_alone_means_local_ai(repo):
    assert cli.main(["init", str(repo), "--yes", "--local-model", "m"]) == 0
    cfg = config_mod.load("repo")
    assert cfg.tool == "local-ai" and cfg.local.base_url == URL


def test_local_flags_with_another_tool_are_refused(repo, capsys):
    assert cli.main(["init", str(repo), "--yes", "--tool", "codex", "--local-model", "m"]) == 1
    assert "only for --tool local-ai" in capsys.readouterr().err and config_mod.projects() == []


def test_the_model_is_asked_with_the_servers_names(repo, machine, terminal, capsys):
    machine(models=["qwen:7b", "bad\x1b[2J", "llama:8b"])
    assert cli.main(["init", str(repo)]) == 0
    assert "[local-ai]" in terminal[1][0] and terminal[1][1] == "Model for local-ai [qwen:7b]: "
    assert len([q for q in terminal[1] if q.startswith("Model")]) == 1
    out = capsys.readouterr().out
    assert "qwen:7b, llama:8b" in out and "\x1b" not in out
    assert config_mod.load("repo").local.model == "qwen:7b"


def test_the_model_question_repeats_without_a_server(capsys):
    def none(url):
        raise OSError

    answers = iter(["", "m"])
    assert first_tool.local_settings(asking=True, probe=none, input_fn=lambda p: next(answers)) == {
        "base_url": URL, "model": "m"}
    assert "No server answers" in capsys.readouterr().out


def test_the_machines_local_section_is_used_and_not_copied(repo):
    set_global("defaults:\n  local: {base_url: 'http://box/v1', model: big}\n")
    assert cli.main(["init", str(repo), "--yes", "--tool", "local-ai"]) == 0
    assert "\nlocal:" not in paths.project_config("repo").read_text()
    cfg = config_mod.load("repo")
    assert (cfg.local.base_url, cfg.local.model) == ("http://box/v1", "big")
    assert first_tool.local_settings("small", machine={"base_url": "http://box/v1", "model": "big"}) == {"model": "small"}


def test_only_the_given_local_keys_are_written(repo):
    set_global("defaults:\n  local: {base_url: 'http://box/v1'}\n")
    assert cli.main(["init", str(repo), "--yes", "--tool", "local-ai", "--local-model", "m"]) == 0
    cfg = config_mod.load("repo")
    assert (cfg.local.base_url, cfg.local.model) == ("http://box/v1", "m")


# ------------------------------------------------------------------ the machine-wide setting
def test_new_project_tool_is_the_default(repo, machine):
    machine("claude")
    settings.set_value("global", None, "new_project_tool", "codex")
    assert cli.main(["init", str(repo), "--yes"]) == 0
    assert config_mod.load("repo").tool == "codex"


def test_new_project_tool_is_only_proposed_in_a_terminal(repo, machine, terminal):
    machine("claude")
    set_global("new_project_tool: codex\n")
    terminal[0].append("claude")
    assert cli.main(["create", "project", "--repo", str(repo)]) == 0
    assert "[codex]" in terminal[1][0] and config_mod.load("repo").tool == "claude"


def test_new_project_tool_leaves_existing_projects_alone(repo):
    projects.init_project(repo, "with")
    projects.init_project(repo, "without")
    path = paths.project_config("without")
    path.write_text("".join(ln for ln in path.read_text().splitlines(True) if not ln.startswith("tool:")))
    set_global("new_project_tool: codex\n")
    assert config_mod.load("with").tool == config_mod.load("without").tool == "claude"


@pytest.mark.parametrize("value", ["toolx", "[codex]", "3"])
def test_new_project_tool_is_checked(value):
    set_global(f"new_project_tool: {value}\n")
    with pytest.raises(ValueError, match="new_project_tool must be empty or one of"):
        config_mod.load_global()
    with pytest.raises(ValueError):
        settings.set_value("global", None, "new_project_tool", "toolx")


# ------------------------------------------------------------------ what the user is told
@pytest.mark.parametrize("tool, claude", [("codex", False), ("claude", True)])
def test_next_steps_name_a_claude_login_only_for_claude(repo, capsys, monkeypatch, tool, claude):
    """The real tool checks of `koi doctor`, on a machine without any AI CLI or login."""
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    monkeypatch.setattr(shutil, "which", lambda *a, **k: None)
    monkeypatch.setattr("koi.doctor.run_checks", lambda cfg: [
        *tool_doctor.check_claude_cli(cfg), *tool_doctor.check_credentials(cfg)])
    assert cli.main(["init", str(repo), "--yes", "--tool", tool]) == 0
    out = capsys.readouterr().out
    assert ("setup-token" in out) is claude and ("Install Claude Code" in out) is claude
    assert f"AI tool: {tool}" in out


def test_new_secrets_file_names_the_tools(repo):
    projects.init_project(repo)
    text = paths.secrets_env().read_text()
    assert "\nOPENAI_API_KEY=\n" in text and "codex login" in text and "\nCOPILOT_GITHUB_TOKEN=\n" in text
    assert "\nGEMINI_API_KEY=\n" in text
    assert text.count("# Tool claude") == 2


def test_an_existing_secrets_file_is_kept(repo):
    paths.secrets_env().parent.mkdir(parents=True, exist_ok=True)
    paths.secrets_env().write_text("A=1\n")
    projects.init_project(repo)
    assert paths.secrets_env().read_text() == "A=1\n"
