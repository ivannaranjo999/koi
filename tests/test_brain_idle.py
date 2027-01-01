"""Brain housekeeping while paused, and the attention file in run context."""

import pytest

from koi import fixed_values
from koi import brainmaint, config as config_mod
from koi import prompts
from koi.engine import Engine

from conftest import FakeRunner, git
from test_engine import FixedBudget, make_engine


def _setup(cfg):
    (cfg.repo / "src").mkdir(exist_ok=True)
    (cfg.repo / "src" / "a.py").write_text("def f():\n    pass\n")
    git("add", ".", cwd=cfg.repo)
    git("commit", "-q", "-m", "add a", cwd=cfg.repo)
    (cfg.dir / "brain").mkdir(exist_ok=True)
    return make_engine(cfg, lambda *a, **k: None)


def _events(e, kind):
    return [r for r in e.store.events(200) if r["kind"] == kind]


def test_paused_tick_runs_housekeeping_once_per_head(cfg):
    e = _setup(cfg)
    e.store.set("paused", "1")
    e.tick()
    assert len(_events(e, "brain_maint")) == 1
    e.store.set("brain_maint_at", "2000-01-01T00:00:00+00:00")  # throttle over, HEAD unchanged
    e.tick()
    assert len(_events(e, "brain_maint")) == 1


def test_not_paused_tick_skips(cfg):
    e = _setup(cfg)
    e.tick()
    assert not _events(e, "brain_maint")


def test_failure_never_breaks_tick(cfg, monkeypatch):
    e = _setup(cfg)
    e.store.set("paused", "1")
    monkeypatch.setattr(brainmaint, "fix", lambda *a, **k: 1 / 0)
    e.tick()
    assert _events(e, "brain_error")


def test_disabled_skips(cfg):
    e = _setup(cfg)
    cfg.brain.enabled = False
    assert e.brain_housekeeping(force=True) is None
    assert not _events(e, "brain_maint")


def test_housekeeping_removes_the_old_generated_outlines_only(cfg):
    e = _setup(cfg)
    old = cfg.dir / "skeleton"
    old.mkdir()
    (old / "src.md").write_text("---\nupdated: 2026-12-01\ntags: [skeleton]\nsource_hash: 1\n---\n\nx\n")
    (old / "mine.md").write_text("# mine\ntags: [skeleton]\n")
    e.brain_housekeeping(force=True)
    assert [p.name for p in old.iterdir()] == ["mine.md"]
    (old / "mine.md").unlink()
    e.brain_housekeeping(force=True)
    assert not old.exists()


ATTENTION = ["missing path: Map - Engine: src/gone.py", "broken link: Map - Engine - Files: [[Nope]]",
             "oversize note: Map - Web: 70 lines (limit 60)", "missing path: Map - Engine parts: src/parts.py",
             "unlisted file: src/koi/new.py", "undescribed file: Map - Web: src/koi/web/a.js",
             "broken link: Map: [[Map - Engine]]"]


def test_attention_keeps_the_lines_of_the_tickets_areas_and_files():
    text = "# Brain needs attention\n\n" + "".join(f"- {ln}\n" for ln in ATTENTION)
    assert brainmaint.attention_for(text, ["engine"], []) == ATTENTION[:2]
    assert brainmaint.attention_for(text, [], ["src/koi/new.py", "src/koi/web/"]) == ATTENTION[4:6]
    assert brainmaint.attention_for(text, ["Web"], ["src/*.py"]) == [ATTENTION[i] for i in (0, 2, 3, 4, 5)]
    assert brainmaint.attention_for(text, [], ["*"]) == [ATTENTION[i] for i in (0, 3, 4, 5)]
    assert brainmaint.attention_for(text, [], []) == []


@pytest.mark.parametrize("areas, want", [(["Engine"], "- missing path: Map - Engine: src/gone.py\n"), ([], None)])
def test_a_run_gets_only_the_attention_lines_of_its_ticket(cfg, areas, want):
    seen = {}

    def agent(role, spec):
        att = spec.workdir / "ctx" / "brain-attention.md"
        seen.setdefault("file", att.read_text() if att.exists() else None)
        seen.setdefault("prompt", (spec.workdir / "ctx" / "prompt.md").read_text())

    e = make_engine(cfg, agent)
    brainmaint.write_attention(cfg.dir / "brain-attention.md", ATTENTION[:1] + ATTENTION[2:3])
    t = e.board.create("T")
    e.board.update(t.id, brain_areas=areas)
    e.tick()
    assert ("brain-attention.md" in seen["prompt"]) is bool(want)
    assert seen["file"] == (want and "# Brain needs attention\n\n" + want)


def test_a_project_without_a_brain_starts_a_run_without_an_error(cfg):
    started = []
    e = make_engine(cfg, lambda role, spec: started.append(role))
    assert not cfg.brain_dir.exists()
    e.board.create("T")
    e.tick()
    assert started and not _events(e, "brain_error")


def test_prompt_mentions_attention_only_when_present():
    base = prompts.user_prompt("planner", "T-1", "/r", [], False, None, False)
    assert "attention" not in base and "ctx/brain/" not in base
    full = prompts.user_prompt("planner", "T-1", "/r", [], False, None, False, has_brain=True, has_attention=True)
    assert "brain-attention.md" in full and "open only the notes for this ticket" in full and "grep" in full


def _oversize_brain(b):
    fm = "---\nupdated: 2026-12-01\ntags: [x]\n---\n"
    secs = "".join(f"## Part {i}\n" + "".join(f"row {i}-{j}\n" for j in range(9)) for i in range(8))
    (b / "Map - Engine.md").write_text(fm + "# Engine\n[[Map]]\n" + secs)
    (b / "Map.md").write_text(fm + "# Map\n[[Map - Engine]]\n")
    (b / "Log.md").write_text(fm + "# Log\n" + "".join(f"- 2026-{12 - i % 3:02d}-01 [[T-{i:03d}]] e{i}\n" for i in range(270)))
    (b / "Decisions.md").write_text("# Decisions\n" + "".join(f"- 2026-11-01 d{i}\n" for i in range(200)))


def test_housekeeping_splits_oversize_notes(cfg):
    e = _setup(cfg)
    b = cfg.dir / "brain"
    _oversize_brain(b)
    before = {ln for f in b.glob("*.md") for ln in f.read_text().splitlines() if ln.startswith(("row ", "- 2026"))}
    res = e.brain_housekeeping(force=True)
    assert res["split"]
    assert not brainmaint.check(b, cfg.repo, fixed_values.BRAIN_MAX_NOTE_LINES).oversize
    assert not brainmaint.check(b, cfg.repo, fixed_values.BRAIN_MAX_NOTE_LINES).broken_links
    after = {ln for f in b.glob("*.md") for ln in f.read_text().splitlines() if ln.startswith(("row ", "- 2026"))}
    assert before <= after
    assert _events(e, "brain_split")
    assert any(d["kind"] == "brain_split" and d["ticket_id"] is None for d in e.store.decisions(None))
    assert e.brain_housekeeping(force=True)["split"] == []


def test_note_that_upkeep_fills_past_the_limit_is_split_in_the_same_pass(cfg):
    """T-537: the rows koi adds for new files push a note over the limit; upkeep splits it itself."""
    e = _setup(cfg)
    b, limit = cfg.dir / "brain", fixed_values.BRAIN_MAX_NOTE_LINES
    name = "Map - Architecture review - Unlisted files"
    fm = "---\nupdated: 2026-12-01\ntags: [x]\n---\n"
    rows = [f"| `src/mod/f{i:02d}.py` | {'does ' + str(i) if i % 9 == 0 else brainmaint.PLACEHOLDER} |" for i in range(60)]
    (cfg.repo / "src/mod").mkdir(parents=True)
    for i in range(60):
        (cfg.repo / f"src/mod/f{i:02d}.py").write_text(f"x = {i}\n")
    git("add", "-A", cwd=cfg.repo)
    git("commit", "-qm", "files", cwd=cfg.repo)
    note = fm + f"# {name}\nUp: [[Map]]\n\n## Unlisted files\n| path | purpose |\n| --- | --- |\n" + "\n".join(rows[:45]) + "\n"
    (b / "Map.md").write_text(fm + f"# Map\n[[{name}]]\n")
    (b / f"{name}.md").write_text(note)
    assert limit * 0.8 < len(note.splitlines()) <= limit
    res = e.brain_housekeeping(force=True)
    assert res["split"] and res["fixed"]
    rep = brainmaint.check(b, cfg.repo, limit)
    assert not (rep.oversize or rep.broken_links or rep.unlisted)
    after = [ln for f in b.glob("*.md") for ln in f.read_text().splitlines()]
    assert all(after.count(r) == 1 for r in rows[:45])


def test_brain_maintain_prints_split(cfg, capsys, monkeypatch):
    e = _setup(cfg)
    _oversize_brain(cfg.dir / "brain")
    from koi import cli  # first: koi.commands.reports cannot be imported before koi.cli
    from koi.commands import reports
    monkeypatch.setattr(cli, "_cfg", lambda args: cfg)
    assert reports.run_brain(None) == 0
    out = capsys.readouterr().out
    assert "split 2" in out or "split 3" in out
    assert "split: Map - Engine: split into" in out
