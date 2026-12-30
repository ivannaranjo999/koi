"""`koi set workflow --dry-run`: the steps before and after, every check, nothing saved (T-551)."""
import io
import sys

import pytest
import yaml

from koi import board as board_mod, cli, config as config_mod, paths, projects, settings
from koi.store import Store
from workflows import short


@pytest.fixture
def proj(repo, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    projects.init_project(repo, "demo")
    monkeypatch.chdir(repo)
    return config_mod.load("demo")


def _wf(*argv):
    return cli.main(["-p", "demo", "--no-input", argv[0], "workflow", *argv[1:]])


def _set(monkeypatch, stages, *argv):
    monkeypatch.setattr(sys, "stdin", io.StringIO(yaml.safe_dump(stages, sort_keys=False)))
    return _wf("set", "--from", "-", *argv)


def _bytes():
    return paths.project_config("demo").read_bytes()


def _stages(capsys):
    capsys.readouterr()
    assert cli.main(["-p", "demo", "get", "workflow", "-o", "yaml"]) == 0
    return yaml.safe_load(capsys.readouterr().out)


def test_preset_preview_shows_both_and_saves_nothing(proj, capsys):
    before = _bytes()
    assert _wf("set", "design", "--dry-run") == 0
    out = capsys.readouterr().out
    old, new = out.split("after (design):")
    assert old.startswith("before (default):") and "Your OK" not in old and "Your OK" in new
    assert out.endswith("dry run: nothing was saved\n") and "\nsaved " not in out
    assert _bytes() == before


def test_the_saving_command_prints_the_same_steps(proj, monkeypatch, capsys):
    before = _bytes()
    assert _set(monkeypatch, short(), "--dry-run") == 0
    preview = capsys.readouterr().out.removesuffix("dry run: nothing was saved\n")
    assert "after (custom):" in preview and _bytes() == before
    assert _set(monkeypatch, short()) == 0
    assert capsys.readouterr().out.startswith(preview + "saved ")
    assert _bytes() != before


def test_keys_without_a_column_are_named(proj, monkeypatch, capsys):
    stages = _stages(capsys)
    review = next(s for s in stages if s["id"] == "review")
    review.update(max_turns=12, on_pass="lint")
    stages.insert(stages.index(review) + 1, {"id": "lint", "tool": "command", "command": "make lint", "on_pass": "ready_to_merge"})
    assert _set(monkeypatch, stages, "--dry-run") == 0
    other = capsys.readouterr().out.split("also changed:\n")[1]
    assert "  review: max_turns 12 (before: not set)\n" in other
    assert '  lint: command "make lint" (before: not set)\n' in other


def test_the_same_steps_are_shown_once(proj, capsys):
    before = _bytes()
    assert _wf("set", "default", "--dry-run") == 0
    out = capsys.readouterr().out
    assert "the steps stay the same" in out and out.count("STAGE ") == 1 and _bytes() == before


@pytest.mark.parametrize("raw", [None, "design", short()])
@pytest.mark.parametrize("argv", [["--dry-run"], []])
def test_what_get_prints_changes_nothing(proj, monkeypatch, capsys, raw, argv):
    """`koi get workflow -o yaml | koi set workflow --from -`: a preset stays a preset, a list keeps its text."""
    if raw is not None:
        settings.write_file("project", "demo", settings.block_text("project", "demo", "workflow", raw))
    before, stages = _bytes(), _stages(capsys)
    assert _set(monkeypatch, stages, *argv) == 0
    assert capsys.readouterr().out.startswith("unchanged (") and _bytes() == before


def test_naming_the_preset_of_the_same_steps_is_saved(proj, monkeypatch, capsys):
    stages = _stages(capsys)
    settings.write_file("project", "demo", settings.block_text("project", "demo", "workflow", stages))
    assert _wf("set", "default") == 0
    assert "the steps stay the same (custom -> default)" in capsys.readouterr().out
    assert yaml.safe_load(_bytes())["workflow"] == "default"


@pytest.mark.parametrize("change, error", [
    ({"roles": ["nobody"]}, "unknown role 'nobody'"), ({"on_pass": "nowhere"}, "nowhere")])
def test_preview_refuses_what_saving_refuses(proj, monkeypatch, capsys, change, error):
    before, stages = _bytes(), short()
    stages[1].update(change)
    assert _set(monkeypatch, stages, "--dry-run") == 1
    out, err = capsys.readouterr()
    assert error in err and "after" not in out and _bytes() == before


def test_preview_of_a_removed_stage_with_tickets(proj, monkeypatch, capsys):
    board = board_mod.Board.for_config(proj)
    t = board.create("Work", status="review")
    before = _bytes()
    with pytest.raises(SystemExit, match="--move-to"):
        _set(monkeypatch, short(), "--dry-run")
    assert _set(monkeypatch, short(), "--dry-run", "--move-to", "in_progress") == 0
    assert f"would move {t.id} to in_progress" in capsys.readouterr().out
    assert board.get(t.id).status == "review" and _bytes() == before


def test_edit_has_no_dry_run(proj, capsys):
    with pytest.raises(SystemExit) as e:
        _wf("edit", "--dry-run")
    assert e.value.code == 2 and "unrecognized arguments: --dry-run" in capsys.readouterr().err


def test_records_of_roles_that_are_gone_still_show(proj, capsys):
    t = board_mod.Board.for_config(proj).create("Old work", status="done", role="security")
    store = Store(proj.db_path)
    rid = store.add_run(t.id, "security", "opus")
    store.update_run(rid, status="success", cost_usd=1.5, quality=1, ended_at="2026-12-01T10:00:00+00:00")
    for argv in (["get", t.id], ["describe", t.id], ["get", "runs"], ["get", "cost"], ["get", "models"], ["get", "models", "-a"]):
        capsys.readouterr()
        assert cli.main(["-p", "demo", *argv]) == 0, argv
        out = capsys.readouterr().out
        if argv not in (["get", t.id], ["get", "models"]):  # the card names no role; `models` lists what koi can pick now
            assert "security" in out, argv
