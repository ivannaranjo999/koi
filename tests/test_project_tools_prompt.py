"""What agents and `koi doctor` are told about declared project tools (T-666). Docker is faked."""
import pytest

from koi import config, doctor, image_prompt, project_image, project_tools, prompts, small_changes
from engine_helpers import happy_agent, make_engine
from test_project_image import make, use
from test_project_image_tools import ZORB, ToolDocker, build, declare

NOTE = "run `zorb check` before you finish"


class LabelDocker(ToolDocker):
    """A built image carries the `LABEL koi.project-tools` line of its file, as Docker does."""

    def __call__(self, cmd, **kw):
        done = super().__call__(cmd, **kw)
        if cmd[1] == "build" and done.returncode == 0:
            checks = project_tools.checks_in(open(cmd[-1] + "/Dockerfile").read())
            if checks:
                import json
                self.images[cmd[cmd.index("-t") + 1]]["labels"][project_tools.CHECKS] = json.dumps(checks)
        return done


@pytest.fixture
def docker(monkeypatch):
    return use(monkeypatch, LabelDocker())


def noted(name="old"):
    declare(ZORB, name=name)
    from test_project_image import koi
    install = [f"install={line}" for line in ZORB["install"]]
    assert koi("set", "project-tool", "zorb", *install, f"check={ZORB['check']}", f"note={NOTE}", project=name) == 0


def sentences(cfg):
    small = small_changes.for_run(cfg, cfg.repo, "builder", None, lambda *a: None)
    return small, "" if small else image_prompt.with_tools(cfg)


@pytest.mark.parametrize("small", [False, True])
def test_built_tools_are_named_once_with_check_and_note(tmp_path, docker, small):
    make(tmp_path, extra="code:\n  small_changes: true\n" if small else "")
    noted()
    assert build() == 0
    cfg = config.load("old")
    section, own = sentences(cfg)
    assert bool(section) is small
    for role in ("builder", "reviewer"):
        prompt = prompts.user_prompt(role, "T-1", "/w", [], False, "b", False, small_changes=section, image_tools=own)
        assert f"zorb: `{ZORB['check']}`. {NOTE}" in prompt
        assert prompt.count("Language versions in this image") == 1 and prompt.count("Project tools installed") == 1
    resolver = prompts.resolver_prompt("T-1", "/w", ["a"], None, small_changes=section, image_tools=own)
    assert resolver.count(NOTE) == 1
    assert "zorb" not in prompts.system_prompt("builder")


def test_declared_but_unbuilt_tools_are_not_claimed(tmp_path, docker):
    make(tmp_path)
    noted()
    cfg = config.load("old")
    assert image_prompt.prompt_line(cfg) == ""  # the shared image
    assert build() == 0
    declare(ZORB, {"name": "jq", "install": ["true"], "check": "jq --version"})
    said = image_prompt.prompt_line(config.load("old"))
    assert "zorb" in said and "jq" not in said


def test_without_tools_the_prompt_stays(tmp_path, docker):
    make(tmp_path)
    assert build() == 0  # language versions only
    assert image_prompt.with_tools(config.load("old")) == ""
    plain = prompts.user_prompt("builder", "T-1", "/w", [], False, "b", False)
    assert prompts.user_prompt("builder", "T-1", "/w", [], False, "b", False, image_tools="") == plain


def test_a_run_of_the_engine_gets_the_line(cfg, monkeypatch):
    monkeypatch.setattr(image_prompt, "with_tools", lambda c: "- Project tools installed in this image: zorb")
    eng = make_engine(cfg, happy_agent)
    eng.board.create("x", status="planned")
    eng.tick()
    [prompt] = [p.read_text() for p in cfg.runs_dir.glob("*/ctx/prompt.md")]
    assert "zorb" in prompt
    assert "zorb" not in next(cfg.runs_dir.glob("*/ctx/system.md")).read_text()


def test_doctor_names_what_is_missing_on_a_local_runner(cfg):
    cfg.runner.kind = "local"
    cfg.project_tools = project_tools.parse([
        {"name": "here", "install": ["touch /koi-must-not-run"], "check": "true"},
        {"name": "gone", "install": ["true"], "check": "koi-no-such-command --version"}])
    from koi.tool_doctor import check_project_tools
    here, gone = check_project_tools(cfg)
    assert here.ok and not gone.ok and not gone.required
    assert "exit code 127" in gone.detail and "install gone" in gone.fix
    assert not [c for c in doctor.run_checks(cfg) if c.name.startswith("project tool")]  # never by the health scan
    assert "gone" in doctor.doctor(cfg)[0]
    cfg.runner.kind = "docker"
    assert check_project_tools(cfg) == []


def test_doctor_ends_a_check_that_hangs(cfg, monkeypatch):
    from koi.tool_doctor import check_project_tools
    monkeypatch.setattr(project_image, "CHECK_SECONDS", 1)
    cfg.runner.kind = "local"
    cfg.project_tools = project_tools.parse([{"name": "slow", "install": ["true"], "check": "sleep 30"}])
    assert "takes longer" in check_project_tools(cfg)[0].detail
