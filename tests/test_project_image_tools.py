"""Declared project tools in the project's agent image (T-664). Docker is faked as in `test_project_image.py`."""
import json
import re
from types import SimpleNamespace

import pytest

from koi import agent_images, cli, config, paths, project_image, project_tools, toolchain_recipes
from koi.runners import docker as docker_runner
from test_project_image import OWN, POM, REAL, SHARED, Docker, image_of, koi, make, use

ZORB = {"name": "zorb", "install": ["curl -fsSLo /usr/local/bin/zorb https://example.com/zorb", "chmod +x /usr/local/bin/zorb"],
        "check": "zorb --version | grep -q '^1'"}
JQ = {"name": "jq", "install": ["apt-get update && apt-get install -y jq"], "check": "jq --version"}


class ToolDocker(Docker):
    """Knows the check commands of project tools too; those in `broken` fail."""

    def __init__(self):
        super().__init__()
        self.broken, self.checked = {}, []

    def __call__(self, cmd, **kw):
        if cmd[1] == "run" and "timeout" in cmd:
            self.calls.append(cmd)
            self.checked.append((cmd[cmd.index("timeout") + 1], cmd[-1]))
            assert cmd[cmd.index("--network") + 1] == "none" and "--user" in cmd
            return SimpleNamespace(returncode=self.broken.get(cmd[-1], 0), stdout="", stderr="boom")
        return super().__call__(cmd, **kw)


@pytest.fixture
def docker(monkeypatch):
    return use(monkeypatch, ToolDocker())


def declare(*tools, name="old"):
    """These tools and no others, with the commands a person uses."""
    for tool in config.load(name).project_tools:
        assert koi("delete", "project-tool", tool.name, project=name) == 0
    for tool in tools:
        install = [f"install={line}" for line in tool["install"]]
        assert koi("set", "project-tool", tool["name"], *install, f"check={tool['check']}", project=name) == 0


def build(yes=True):
    return koi("run", "image", "--for-project", *(["--yes"] if yes else []))


def approved():
    return cli._stores(config.load("old"))[0].get(project_tools.APPROVED)


def parsed(*tools):
    return project_tools.parse(list(tools))


# ------------------------------------------------------------------ the steps
def test_a_file_without_tools_is_as_before():
    recipes = [toolchain_recipes.by_key("java-6")]
    assert project_image.render(SHARED, recipes, []) == project_image.render(SHARED, recipes)
    assert "project-tools" not in project_image.render(SHARED, recipes)


@pytest.mark.parametrize("line", ["--mount=type=bind x", '["sh", "-c", "x"]', "cat <<EOF > /x", "echo \u202e é", "echo a\tb"])
def test_lines_docker_would_read_itself_reach_the_shell_unchanged(line):
    text = "\n".join(project_tools.steps(parsed({**ZORB, "install": [line]})))
    [step] = re.findall(r"^RUN (.*)$", text, re.M)
    assert json.loads(step) == ["/bin/sh", "-c", line] and "<<" not in step and text.isascii()


def test_a_last_backslash_never_joins_the_next_line():
    with pytest.raises(ValueError, match="backslash"):
        parsed({**ZORB, "install": ["make install \\ "]})
    tool = project_tools.ProjectTool("zorb", ("make install \\",), "zorb")  # past the check of `parse`
    text = "\n".join(project_tools.steps([tool]))
    [step] = re.findall(r"^RUN (.*)$", text, re.M)
    assert json.loads(step)[-1] == "make install \\" and not re.search(r"\\$", text, re.M)
    assert project_tools.checks_in(text) == {"zorb": "zorb"}


def test_the_file_carries_any_check():
    check = """a 'b' "c" \\d $HOME é # x"""
    text = project_image.render(SHARED, [], parsed(JQ, {**ZORB, "check": check}))
    assert project_tools.checks_in(text) == {"jq": "jq --version", "zorb": check}
    [value] = re.findall(r"^LABEL koi\.project-tools='(.*)'$", text, re.M)
    assert "'" not in value
    assert text.index("RUN apt-get") < text.index("RUN curl") < text.index("LABEL koi.project-tools")
    with pytest.raises(ValueError, match="cannot read"):
        project_tools.checks_in("LABEL koi.project-tools='{'\n")


def test_hidden_characters_are_shown():
    assert project_tools.shown("a\u202eb\t\ud800é") == "a\\u202eb\\t\\ud800é"


# ------------------------------------------------------------------ asking and building
def test_nothing_is_written_or_built_before_the_yes(tmp_path, docker, monkeypatch, capsys):
    make(tmp_path, files={})
    declare(ZORB)
    assert build(yes=False) == 1
    out = capsys.readouterr().out
    assert all(line in out for line in [*ZORB["install"], ZORB["check"], "run as root", "internet"])
    monkeypatch.setattr("koi.prompt.interactive", lambda args=None: True)
    monkeypatch.setattr("koi.prompt.confirm", lambda text, *a: "old versions" in text)
    assert build(yes=False) == 0
    assert "delete todo" not in capsys.readouterr().out
    assert not docker.builds() and not project_image.read("old") and image_of() == SHARED and approved() is None


def test_a_tool_is_built_once_checked_and_survives_a_rebuild(tmp_path, docker, capsys):
    make(tmp_path, files={"pom.xml": POM})
    declare(ZORB)
    assert build() == 0
    text = project_image.read("old")
    assert image_of() == OWN and docker.has(OWN) == ["java-6"] and docker.checked == [(f"{OWN}-new", ZORB["check"])]
    assert text.index("java-6") < text.index(f"RUN {ZORB['install'][0]}\nRUN {ZORB['install'][1]}\n")
    assert approved() == project_tools.digest(config.load("old").project_tools)
    assert build() == 0 and len(docker.builds()) == 1 and "already built" in capsys.readouterr().out
    declare(ZORB, JQ)  # nobody said yes to jq
    docker.shared(SHARED, "2.1.400", docker_runner.agent_image_hash())
    assert f"{OWN}: built on" in agent_images.rebuild_stale_image(OWN, docker)
    assert project_image.read("old") == text and len(docker.checked) == 2
    assert approved() == project_tools.digest(parsed(ZORB))


@pytest.mark.parametrize("code, says", [(1, r"fails \(exit code 1\)"), (124, "takes longer than 50 seconds")])
def test_a_failed_check_keeps_the_old_image_and_file(tmp_path, docker, capsys, code, says):
    make(tmp_path, files={})
    declare(JQ)
    assert build() == 0
    before, text = docker.images[OWN], project_image.read("old")
    declare(JQ, ZORB)
    docker.broken = {ZORB["check"]: code}
    assert build() == 1
    err = capsys.readouterr().err
    assert re.search(f"project tool zorb: its check .* {says} in the new image: boom; the old image was kept", err)
    assert docker.images[OWN] is before and project_image.read("old") == text and f"{OWN}-new" not in docker.images


def test_removed_tools_leave_with_the_next_build(tmp_path, docker, capsys):
    make(tmp_path, files={})
    declare(JQ, ZORB)
    assert build() == 0
    declare(JQ)
    assert build() == 0 and "zorb" not in project_image.read("old") and len(docker.builds()) == 2
    declare()
    capsys.readouterr()
    assert build() == 0 and len(docker.builds()) == 2
    out = capsys.readouterr().out
    assert f"koi -p old set config runner.image {SHARED}" in out and "still in use with everything" in out
    assert koi("set", "config", "runner.image", SHARED) == 0
    capsys.readouterr()
    assert build() == 0 and "Back to" not in capsys.readouterr().out


# ------------------------------------------------------------------ what is the user's stays so
def test_an_edited_file_gets_no_tool_but_the_lines_are_printed(tmp_path, docker, capsys):
    make(tmp_path, files={})
    declare(JQ)
    assert build() == 0
    yes, file = approved(), paths.project_image_file("old")
    file.write_text(mine := file.read_text() + "RUN true\n")
    declare(JQ, ZORB)
    capsys.readouterr()
    assert build() == 0
    out = capsys.readouterr().out
    assert "because you edited it" in out and f"RUN {ZORB['install'][0]}" in out.split("Image for")[0]
    assert "RUN apt-get" not in out.split("Image for")[0]  # already there
    assert file.read_text() == mine and approved() == yes
    file.write_text(mine + "\n".join(project_tools.not_in(mine, parsed(JQ, ZORB))) + "\n")
    docker.checked.clear()
    assert build() == 0 and "by hand" not in capsys.readouterr().out
    assert [c for _, c in docker.checked] == [JQ["check"], ZORB["check"]] and approved() != yes
    file.write_text(file.read_text() + "LABEL koi.project-tools=oops\n")
    assert build() == 1 and "cannot read the line" in capsys.readouterr().err


def test_an_own_image_and_the_local_runner_change_nothing(tmp_path, docker, capsys):
    make(tmp_path, files={}, extra="runner: {image: 'mine:1'}\n")
    docker.add("mine:1", labels={"koi.code": ""}, claude="", has=[])
    declare(ZORB)
    assert build() == 1
    said = capsys.readouterr()
    assert "your own image" in said.out and f"RUN {ZORB['install'][0]}" in said.out and "koi did not build" in said.err
    make(tmp_path, "local", {}, "runner: {kind: local}\n")
    declare(ZORB, name="local")
    assert koi("run", "image", "--for-project", "--yes", project="local") == 1
    assert "not checked by koi" in (err := capsys.readouterr().err) and "zorb (`zorb --version" in err
    assert not docker.builds() and not docker.checked and image_of() == "mine:1"


def test_steps_are_valid_shell():
    for step in re.findall(r"^RUN (.*)$", "\n".join(project_tools.steps(parsed(JQ, ZORB))), re.M):
        assert REAL(["sh", "-n", "-c", step], capture_output=True).returncode == 0
