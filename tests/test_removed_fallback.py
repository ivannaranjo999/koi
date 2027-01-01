"""`fallback_stages` is gone (T-626): a set `fallback_tool` counts for every agent stage, and koi says so once."""

import pytest

from removed_helpers import dump

from koi import config as config_mod, fallback, paths, removed_settings

ALL = ["backlog", "planned", "in_progress", "review"]  # `planned` runs the builder too


@pytest.fixture
def files(tmp_path):
    paths.projects_config_dir().mkdir(parents=True)

    def write(own, defaults=None):
        paths.project_config("demo").write_text(dump({"project": {"repo": str(tmp_path)}, **own}))
        paths.global_config().write_text(dump({"defaults": defaults} if defaults else {}))
    return write


def test_the_stages_of_the_default_workflow():
    wf = config_mod.default_workflow()
    assert [s.id for s in wf.stages if fallback.stage_may(s)] == ALL


@pytest.mark.parametrize("own, defaults, said", [
    ({"fallback_tool": "codex"}, None, ["demo.yaml: fallback_stages was empty, now every agent stage may run on codex"]),
    ({"fallback_tool": "codex", "fallback_stages": []}, None, ["fallback_stages was empty"]),
    ({"fallback_tool": "codex", "fallback_stages": ["in_progress"]}, None, ['fallback_stages was ["in_progress"]']),
    ({"fallback_tool": "codex", "fallback_stages": ALL}, None, ["removed fallback_stages ("]),
    ({"fallback_tool": "codex", "fallback_stages": ["backlog", "in_progress", "review"]}, None, ["fallback_stages was"]),
    ({"fallback_stages": ["in_progress"]}, None, ["removed fallback_stages ("]),  # no tool: nothing falls back
    ({}, {"fallback_tool": "codex"}, ["demo.yaml: fallback_stages was empty"]),
    ({}, {"fallback_tool": "codex", "fallback_stages": ["in_progress"]},
     ['koi.yaml: settings koi no longer has: defaults.fallback_stages was ["in_progress"]']),
    ({"fallback_tool": "codex"}, {"fallback_stages": ["in_progress"]},
     ["removed defaults.fallback_stages", 'demo.yaml: fallback_stages was ["in_progress"]']),
    ({"fallback_tool": "codex", "fallback_stages": ["in_progress"], "workflow": "gone"}, None, ["fallback_stages was"]),
    ({}, None, []),
])
def test_the_step_says_when_more_stages_may_fall_back(files, capsys, own, defaults, said):
    files(own, defaults)
    removed_settings.clean_files()
    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == len(said) and all(s in line for s, line in zip(said, lines))
    assert "fallback_stages" not in paths.project_config("demo").read_text() + paths.global_config().read_text()
    removed_settings.clean_files()
    assert capsys.readouterr().err == ""


def test_a_line_that_changes_nothing_in_the_file_leaves_no_copy(files):
    files({"fallback_tool": "codex"})
    before = paths.project_config("demo").read_bytes()
    removed_settings.clean_files()
    assert paths.project_config("demo").read_bytes() == before and not paths.config_backups_dir().exists()


def test_a_fallback_tool_set_later_is_not_news(files, capsys):
    files({})
    removed_settings.clean_files()
    files({"fallback_tool": "codex"})
    removed_settings.clean_files()
    assert capsys.readouterr().err == ""
