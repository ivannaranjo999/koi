"""Project tools: the `project_tools` key and koi get, describe, set and delete project-tool (T-663)."""
import json

import pytest
import yaml

from koi import cli, config as config_mod, paths, project_tools, projects

CURL = 'echo "abc123  /usr/local/bin/zorb" | sha256sum -c'
LONG = "curl -fsSL https://example.com/" + "very-long-part/" * 20 + "zorb -o /usr/local/bin/zorb && chmod +x x # y: z"


@pytest.fixture
def proj(repo, monkeypatch):
    projects.init_project(repo, "demo")
    monkeypatch.chdir(repo)
    return paths.project_config("demo")


def koi(capsys, *argv, code=0) -> str:
    capsys.readouterr()
    assert cli.main(["--no-input", *argv]) == code
    out, err = capsys.readouterr()
    return out + err


def test_a_tool_koi_never_heard_of_is_declared_shown_and_removed(proj, capsys):
    before = proj.read_text()
    out = koi(capsys, "set", "project-tool", "zorb", f"install={LONG}", f"install={CURL}", "check=zorb  --version")
    assert "declared the project tool zorb" in out and "not in the agents' image" in out
    [tool] = config_mod.load("demo").project_tools
    assert tool.install == (LONG, CURL) and tool.check == "zorb  --version"  # shell lines stay as typed
    assert proj.read_text().startswith(before)  # the rest of the file, comments included, is untouched
    assert "zorb" in koi(capsys, "get", "project-tools")
    assert CURL in koi(capsys, "describe", "project-tool", "zorb")
    assert json.loads(koi(capsys, "get", "project-tools", "-o", "json"))[0]["install"] == [LONG, CURL]
    koi(capsys, "set", "config", "billing.max_parallel", "3")  # the file can still be edited
    assert "removed" in koi(capsys, "delete", "project-tool", "zorb")
    assert "project_tools" not in proj.read_text() and config_mod.load("demo").billing.max_parallel == 3


def test_set_changes_only_what_is_given_and_keeps_the_place(proj, capsys):
    for name in ("a", "b"):
        koi(capsys, "set", "project-tool", name, "install=true", "check=true", "note=first")
    koi(capsys, "set", "project-tool", "a", "check=false")
    assert [(t.name, t.check, t.note) for t in config_mod.load("demo").project_tools] == [("a", "false", "first"), ("b", "true", "first")]
    koi(capsys, "set", "project-tool", "a", "note=")
    assert config_mod.load("demo").project_tools[0].note == ""
    assert "unchanged" in koi(capsys, "set", "project-tool", "a", "check=false")


def test_what_is_wrong_writes_nothing(proj, capsys):
    before = proj.read_text()
    assert "needs install=" in koi(capsys, "set", "project-tool", "zorb", "check=true", code=1)
    assert "needs a name" in koi(capsys, "set", "project-tool", "Bad Name", "install=x", "check=x", code=1)
    assert "control characters" in koi(capsys, "set", "project-tool", "zorb", "install=a\nb", "check=x", code=1)
    assert "no project tool" in koi(capsys, "delete", "project-tool", "zorb", code=1)
    assert "no project tool" in koi(capsys, "describe", "project-tool", "zorb", code=1)
    with pytest.raises(SystemExit):
        cli.main(["set", "project-tool", "zorb", "check=a", "check=b"])
    assert proj.read_text() == before


@pytest.mark.parametrize("raw, said", [
    ("zorb", "must be a list of tools"),
    (["zorb"], "entry 1 must be a mapping"),
    ([{"name": "-x"}], "needs a name"),
    ([{"name": "z", "install": "apt", "check": "z"}], "install must be a list"),
    ([{"name": "z", "install": ["a \\"], "check": "z"}], "backslash"),
    ([{"name": "z", "install": ["a"], "check": " "}], "check must be a line"),
    ([{"name": "z", "install": ["a"], "check": "z", "note": "a\nb"}], "note must be one line"),
    ([{"name": "z", "install": ["a"], "check": "z", "user": "root"}], "unknown key user"),
    ([{"name": "z", "install": ["a"], "check": "z"}] * 2, "declared twice"),
    ([{"name": "z", "install": ["a" * 1001], "check": "z"}], "longer than 1000"),
])
def test_a_bad_entry_is_one_sentence(proj, raw, said):
    proj.write_text(proj.read_text() + yaml.safe_dump({"project_tools": raw}))
    with pytest.raises(ValueError, match=said) as e:
        config_mod.load("demo")
    assert str(e.value).startswith("project demo: project_tools") and "\n" not in str(e.value)


def test_the_command_says_a_bad_entry_without_a_traceback(proj, capsys):
    proj.write_text(proj.read_text() + "project_tools: [zorb]\n")
    assert koi(capsys, "get", "project-tools", code=1).startswith("koi: project demo: project_tools: entry 1")


def test_only_the_project_file_counts(proj):
    assert config_mod.load("demo").project_tools == []
    g = paths.global_config()
    g.write_text((g.read_text() if g.exists() else "") + "\ndefaults:\n  project_tools:\n  - {name: z, install: [a], check: z}\n")
    assert config_mod.load("demo").project_tools == []


def test_the_digest_follows_what_runs():
    def tools(**change):
        return project_tools.parse([{"name": "z", "install": ["a"], "check": "c", **change}])

    base = project_tools.digest(tools())
    assert base == project_tools.digest(tools(note="only words")) and len(base) == 64
    assert len({base, *(project_tools.digest(tools(**c)) for c in ({"name": "y"}, {"install": ["a", "b"]}, {"check": "d"}))}) == 4
