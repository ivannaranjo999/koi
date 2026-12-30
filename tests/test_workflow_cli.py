"""`koi get workflow`, `koi set|edit workflow` and the removed-stage rules (T-091). The editor is a fake; nothing real runs."""
import subprocess
from pathlib import Path

import pytest
import yaml

from koi import board as board_mod, cli, config as config_mod, paths, projects, settings, workflow as w
from koi.store import Store
from workflows import short


@pytest.fixture
def proj(repo, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    pdir = projects.init_project(repo, "demo")
    monkeypatch.chdir(repo)
    return config_mod.load(pdir.name)


@pytest.fixture
def editor(monkeypatch):
    """Fake $EDITOR: replaces the file's content with `script` (set by the test) and returns `rc`."""
    state = {"text": None, "rc": 0, "calls": 0}

    def fake_call(cmd, *a, **kw):
        state["calls"] += 1
        if state["text"] is not None:
            with open(cmd[-1], "w") as f:
                f.write(state["text"])
        return state["rc"]

    monkeypatch.setenv("EDITOR", "fake-editor --flag")
    monkeypatch.delenv("VISUAL", raising=False)
    monkeypatch.setattr(subprocess, "call", fake_call)
    return state


def _wf(*argv):
    return cli.main(["-p", "demo", "--no-input", argv[0], "workflow", *argv[1:]])


def _project_file(proj):
    return paths.project_config(proj.name)


def _text(proj):
    return _project_file(proj).read_text()


def _stage_list():
    """A valid 2-stage workflow as YAML text (the body the editor writes)."""
    return yaml.safe_dump(short(), sort_keys=False)


@pytest.fixture
def short_file(tmp_path):
    """That list in a file, for `koi set workflow --from`."""
    f = tmp_path / "short.yaml"
    f.write_text(_stage_list())
    return str(f)


def test_show_without_a_workflow_key_is_default(proj, capsys):
    assert cli.main(["-p", "demo", "get", "workflow"]) == 0
    out = capsys.readouterr().out
    assert "workflow is default (the file has no workflow: key)" in out and "validation: ok" in out
    assert "in_progress" in out and "ROLES" in out


def test_show_calls_a_stage_list_custom(proj, tmp_path, capsys):
    f = tmp_path / "wf.yaml"
    f.write_text("- {id: in_progress, roles: [builder]}\n- {id: done, kind: automatic}\n")
    assert _wf("set", "--from", str(f)) == 0
    capsys.readouterr()
    assert cli.main(["-p", "demo", "get", "workflow"]) == 0
    assert "workflow is custom (a list of stages in the project file)" in capsys.readouterr().out


def test_show_names_a_preset_and_lists_stages(proj, capsys):
    assert _wf("set", "design") == 0
    capsys.readouterr()
    assert cli.main(["-p", "demo", "get", "workflow"]) == 0
    out = capsys.readouterr().out
    assert "the preset design" in out
    assert out.count("\n") >= 8  # header + 7 stages + verdict


def test_show_invalid_workflow_exits_1(proj, capsys):
    proj_text = _text(proj) + "workflow:\n  - id: a\n    on_pass: nowhere\n"
    _project_file(proj).write_text(proj_text)
    assert cli.main(["-p", "demo", "get", "workflow"]) == 1
    err = capsys.readouterr().err
    assert "validation: invalid" in err and "nowhere" in err
    assert _text(proj) == proj_text


def test_preset_writes_the_preset(proj, capsys):
    assert _wf("set", "design") == 0
    assert "saved" in capsys.readouterr().out
    assert yaml.safe_load(_text(proj))["workflow"] == "design"
    assert config_mod.load(proj.name).workflow.ids == w.preset("design").ids


@pytest.mark.parametrize("name", ["nope", "standard", "solo", "strict", "docs-only"])
def test_preset_unknown_name_is_a_usage_error(proj, capsys, name):
    before = _text(proj)
    with pytest.raises(SystemExit) as e:
        _wf("set", name)
    assert e.value.code == 2 and _text(proj) == before
    err = capsys.readouterr().err
    assert "default" in err and "design" in err


def test_preset_same_as_current_is_unchanged(proj, capsys):
    assert _wf("set", "design") == 0
    before = _text(proj)
    assert _wf("set", "design") == 0
    assert "unchanged" in capsys.readouterr().out
    assert _text(proj) == before


def test_removing_an_occupied_stage_needs_move_to_and_changes_nothing(proj, short_file):
    b = board_mod.Board.for_config(proj)
    t = b.create("Work", status="review")
    before = _text(proj)
    with pytest.raises(SystemExit) as e:
        _wf("set", "--from", short_file)  # it has no review stage
    msg = str(e.value)
    assert t.id in msg and "--move-to" in msg and "nothing was changed" in msg
    assert _text(proj) == before
    assert b.get(t.id).status == "review"


def test_move_to_moves_tickets_with_a_log_line(proj, short_file, capsys):
    b = board_mod.Board.for_config(proj)
    t = b.create("Work", status="review")
    assert _wf("set", "--from", short_file, "--move-to", "in_progress") == 0
    out = capsys.readouterr().out
    assert f"moved {t.id} to in_progress" in out
    moved = board_mod.Board.for_config(config_mod.load(proj.name)).get(t.id)
    assert moved.status == "in_progress"
    assert "workflow change" in moved.body and "review removed" in moved.body
    assert yaml.safe_load(_text(proj))["workflow"] == yaml.safe_load(_stage_list())


def test_move_to_must_be_a_surviving_stage(proj, short_file):
    b = board_mod.Board.for_config(proj)
    t = b.create("Work", status="review")
    before = _text(proj)
    with pytest.raises(SystemExit) as e:
        _wf("set", "--from", short_file, "--move-to", "review")  # removed itself
    assert "not a stage of the new workflow" in str(e.value)
    assert _text(proj) == before and b.get(t.id).status == "review"


def test_running_ticket_in_a_removed_stage_refuses(proj, short_file):
    b = board_mod.Board.for_config(proj)
    t = b.create("Work", status="review")
    Store(paths.project_db(proj.name)).add_run(t.id, "reviewer", "small")
    before = _text(proj)
    with pytest.raises(SystemExit) as e:
        _wf("set", "--from", short_file, "--move-to", "in_progress")
    assert "engine is running" in str(e.value) and t.id in str(e.value)
    assert _text(proj) == before and b.get(t.id).status == "review"


def test_paused_ticket_returning_to_a_removed_stage_follows_the_move(proj, short_file):
    b = board_mod.Board.for_config(proj)
    t = b.create("Work", status="paused", return_to="review")
    assert _wf("set", "--from", short_file, "--move-to", "in_progress") == 0
    got = board_mod.Board.for_config(config_mod.load(proj.name)).get(t.id)
    assert got.status == "paused" and got.meta["return_to"] == "in_progress"


def test_edit_saves_a_valid_list_with_editor_stubbed(proj, editor, capsys):
    editor["text"] = _stage_list()
    assert _wf("edit") == 0
    assert editor["calls"] == 1
    assert config_mod.load(proj.name).workflow.ids == ["backlog", "in_progress", "done"]


def test_edit_invalid_is_rejected_and_file_untouched(proj, editor, capsys):
    before = _text(proj)
    editor["text"] = _stage_list().replace("on_pass: done", "on_pass: nowhere")
    assert _wf("edit") == 1
    err = capsys.readouterr().err
    assert "nowhere" in err and "nothing was changed" in err
    assert _text(proj) == before


def test_edit_yaml_error_is_rejected(proj, editor, capsys):
    before = _text(proj)
    editor["text"] = "- id: [unclosed\n"
    assert _wf("edit") == 1
    assert "not valid YAML" in capsys.readouterr().err
    assert _text(proj) == before


def test_edit_without_changes_says_so(proj, editor, capsys):
    before = _text(proj)
    editor["text"] = None  # the editor leaves the file as it was
    assert _wf("edit") == 0
    assert "no changes" in capsys.readouterr().out
    assert _text(proj) == before


def test_edit_header_names_every_preset(proj, monkeypatch):
    seen = []

    def read_only(cmd, *a, **kw):
        seen.append(Path(cmd[-1]).read_text())
        return 0

    monkeypatch.setenv("EDITOR", "fake-editor")
    monkeypatch.delenv("VISUAL", raising=False)
    monkeypatch.setattr(subprocess, "call", read_only)
    assert _wf("edit") == 0
    header = seen[0].splitlines()[0]
    assert all(name in header for name in w.PRESETS), header


def test_edit_editor_failure_changes_nothing(proj, editor, capsys):
    before = _text(proj)
    editor["text"] = _stage_list()
    editor["rc"] = 3
    assert _wf("edit") == 1
    assert "nothing was changed" in capsys.readouterr().err
    assert _text(proj) == before


def test_edit_removal_is_checked_too(proj, editor):
    b = board_mod.Board.for_config(proj)
    t = b.create("Work", status="review")
    before = _text(proj)
    editor["text"] = _stage_list()  # drops review/testing/...
    with pytest.raises(SystemExit):
        _wf("edit")
    assert _text(proj) == before and b.get(t.id).status == "review"


def test_edit_keeps_other_keys_and_their_comments(proj, editor):
    _project_file(proj).write_text(_text(proj) + "# keep me\nlimits:\n  max_same_file: 2  # comment\n")
    editor["text"] = _stage_list()
    assert _wf("edit") == 0
    text = _text(proj)
    assert "# keep me" in text and "max_same_file: 2  # comment" in text
    assert config_mod.load(proj.name).workflow.ids == ["backlog", "in_progress", "done"]


@pytest.mark.parametrize("argv, says", [
    ([], "give a preset NAME or --from FILE"), (["design", "--from", "x"], "give a preset NAME"), (["tool=codex"], "for one stage"),
    (["--stage", "review"], "needs what to change"), (["--stage", "review", "--from", "x"], "replaces the whole"),
    (["--stage", "review", "nope=1"], "is not KEY=VALUE"), (["--stage", "review", "tool="], "must not be empty"),
    (["--stage", "review", "tool=codex", "--approve"], "goes with mcp"), (["design", "--approve"], "--approve goes with")])
def test_set_says_what_is_missing(proj, capsys, argv, says):
    before = _text(proj)
    with pytest.raises(SystemExit) as e:
        _wf("set", *argv)
    assert e.value.code == 2 and says in capsys.readouterr().err and _text(proj) == before


def test_every_preset_is_explained():
    from koi.commands import workflow_cmd

    assert set(workflow_cmd.PRESET_HELP) == set(w.PRESETS)


def test_show_takes_no_name(proj):
    with pytest.raises(SystemExit) as e:
        cli.main(["-p", "demo", "get", "workflow", "design"])
    assert e.value.code == 2


def test_block_text_round_trips_a_stage_list(proj):
    stages = [{"id": "a", "roles": ["planner"], "on_pass": "done"}, {"id": "done", "kind": "automatic"}]
    text = settings.block_text("project", proj.name, "workflow", stages)
    assert yaml.safe_load(text)["workflow"] == stages
    assert settings.read_path("project", proj.name, ["workflow"]) == (False, None)


def test_removed_stages_order_and_content():
    old, new = w.default_workflow(), w.parse_workflow(short())
    assert w.removed_stages(old, new) == [s for s in old.ids if s not in new.ids]
    assert w.removed_stages(new, new) == []
