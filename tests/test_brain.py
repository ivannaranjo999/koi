"""Project brain: pure functions in koi.brain, config parsing and the manual `done` path."""

from pathlib import Path

import pytest

from koi import brain, brain_rules, config as config_mod, config_template, ops, ops_brain
from koi.board import Board
from koi.store import Store


def note(body: str = "text", updated: str = "2026-12-08", link: bool = True) -> str:
    tail = "\nSee [[Map]]." if link else ""
    return f"---\nupdated: {updated}\n---\n{body}{tail}\n"


# ------------------------------------------------------------------ names
@pytest.mark.parametrize("name", ["Brief.md", "Map.md", "Map - Engine.md", "Map - web ui_2.md",
                                  "Decisions.md", "Log.md", "Log 2026-11.md"])
def test_valid_names(name):
    assert brain.valid_name(name)


@pytest.mark.parametrize("name", ["", "Notes.md", "../Brief.md", "sub/Brief.md", "Map - ../x.md", "Map - .md",
                                  "Map - a/b.md", "Log 2026-13.md", "Log 26-11.md", "brief.md", "Brief.txt",
                                  "Map - ...md", "..\\Brief.md"])
def test_invalid_names(name):
    assert not brain.valid_name(name)


# ------------------------------------------------------------------ assemble
def test_assemble_copies_brief_map_and_listed_existing_areas(tmp_path):
    b = tmp_path / "brain"
    b.mkdir()
    for name in ("Brief.md", "Map.md", "Map - Engine.md", "Map - Web.md", "Decisions.md", "Log.md"):
        (b / name).write_text(note(name))
    dest = tmp_path / "ctx" / "brain"
    got = brain.assemble(b, ["Engine", "Missing", "../etc", "Engine"], dest, 10_000)
    assert got == ["Brief.md", "Map.md", "Map - Engine.md"]
    assert sorted(p.name for p in dest.iterdir()) == sorted(got + ["Decisions (tail).md"])


def test_assemble_honours_max_bytes_for_area_notes(tmp_path):
    b = tmp_path / "brain"
    b.mkdir()
    (b / "Brief.md").write_text("x" * 100)
    (b / "Map.md").write_text("x" * 100)
    (b / "Map - A.md").write_text("x" * 100)
    (b / "Map - B.md").write_text("x" * 100)
    got = brain.assemble(b, ["A", "B"], tmp_path / "dest", 320)
    assert got == ["Brief.md", "Map.md", "Map - A.md"]
    # Brief and Map always go in, even when they alone are over the limit
    assert brain.assemble(b, ["A"], tmp_path / "dest2", 10) == ["Brief.md", "Map.md"]


def test_assemble_copies_runtimes_note_beyond_max_bytes(tmp_path):
    b = tmp_path / "brain"
    b.mkdir()
    for name in ("Brief.md", "Map.md", "Runtimes.md"):
        (b / name).write_text("x" * 100)
    assert brain.assemble(b, [], tmp_path / "d", 10) == ["Brief.md", "Map.md", "Runtimes.md"]
    (b / "Runtimes.md").unlink()
    assert brain.assemble(b, [], tmp_path / "d2", 10) == ["Brief.md", "Map.md"]


def test_assemble_without_brain_creates_nothing(tmp_path):
    dest = tmp_path / "ctx" / "brain"
    assert brain.assemble(tmp_path / "nope", ["A"], dest, 100) == []
    assert not dest.exists()


# ------------------------------------------------------------------ links and size
def test_check_note_requires_a_wikilink_except_log_and_decisions():
    assert "no [[wikilink]]" in brain_rules.check_note("Map.md", note(link=False), 60)
    assert "no [[wikilink]]" in brain_rules.check_note("Map - Engine.md", note(link=False), 60)
    assert brain_rules.check_note("Map.md", note("see [[Brief|the brief]]", link=False), 60) is None
    for name in ("Decisions.md", "Log.md", "Log 2026-11.md"):
        assert brain_rules.check_note(name, note(link=False), 60) is None


def test_append_only_names():
    for stem in ("Log 2026-11", "Decisions 2026-12", "Decisions 2026-12 part 2"):
        assert brain_rules.is_archive(stem) and brain_rules.is_append_only(stem)
    for stem in ("Log", "Decisions"):
        assert brain_rules.is_append_only(stem) and not brain_rules.is_archive(stem)
    for stem in ("Map", "Map - Log 2026-11", "Brief"):
        assert not brain_rules.is_append_only(stem)


def test_size_warning_over_80_percent():
    assert not brain_rules.size_warning("a\n" * 48, 60)
    assert brain_rules.size_warning("a\n" * 49, 60)
    assert not brain_rules.size_warning("", 60)


def test_broken_links(tmp_path):
    (tmp_path / "Map.md").write_text(note("[[Brief]] [[Map - Gone]] [[T-012]] [[Brief|x]]"))
    (tmp_path / "Brief.md").write_text(note("[[Map#h]] [[Nope|alias]]"))
    assert brain_rules.broken_links(tmp_path) == ["Brief: [[Nope]]", "Map: [[Map - Gone]]"]
    assert brain_rules.broken_links(tmp_path / "missing") == []


# ------------------------------------------------------------------ validate
def test_validate_rules(tmp_path):
    d = tmp_path / "out"
    d.mkdir()
    (d / "Brief.md").write_text(note("fine"))
    (d / "Notes.md").write_text(note("bad name"))
    (d / "Map.md").write_text(note("\n".join(["line"] * 70)))
    (d / "Decisions.md").write_text("# no frontmatter\n")
    (d / "Log.md").write_text("---\ntitle: x\n---\nno updated\n")
    (d / "Map - Keys.md").write_text(note("key sk-ant-abc123"))
    (d / "Map - Gh.md").write_text(note("ghp_abcdef"))
    (d / "Map - Pem.md").write_text(note("-----BEGIN RSA PRIVATE KEY-----"))
    (d / "Map - Env.md").write_text(note("GITHUB_TOKEN=abc"))
    (d / "Map - Plain.md").write_text(note("no link", link=False))
    ok, problems = brain.validate(sorted(d.iterdir()), 60, append_only=())
    assert [p.name for p in ok] == ["Brief.md"]
    assert "Map - Plain.md: has no [[wikilink]]" in "\n".join(problems)
    text = "\n".join(problems)
    assert "Notes.md: not an allowed note name" in text
    assert "Map.md:" in text and "split" in text
    assert "Decisions.md: needs frontmatter" in text and "Log.md: needs frontmatter" in text
    for name in ("Map - Keys.md", "Map - Gh.md", "Map - Pem.md", "Map - Env.md"):
        assert f"{name}: looks like it contains a secret" in text


def test_validate_rejects_symlinks(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text(note("outside"))
    d = tmp_path / "out"
    d.mkdir()
    (d / "Brief.md").symlink_to(secret)
    ok, problems = brain.validate([d / "Brief.md"], 60)
    assert ok == [] and "not a regular file" in problems[0]


# ------------------------------------------------------------------ stage / apply
def test_stage_then_apply(tmp_path):
    out, pending, b = tmp_path / "out", tmp_path / "pending" / "T-001", tmp_path / "brain"
    out.mkdir()
    (out / "Brief.md").write_text(note("v1"))
    (out / "Bad.md").write_text(note("x"))
    staged, problems, _ = brain.stage(out, pending, 60)
    assert staged == ["Brief.md"] and len(problems) == 1
    # a later run overwrites the same name
    (out / "Brief.md").write_text(note("v2"))
    brain.stage(out, pending, 60)
    assert not b.exists()
    assert brain.apply(pending, b) == ["Brief.md"]
    assert (b / "Brief.md").read_text() == note("v2")
    assert not pending.exists()
    assert not list(b.glob(".tmp-*"))


def test_stage_without_out_brain(tmp_path):
    assert brain.stage(tmp_path / "missing", tmp_path / "p", 60) == ([], [], [])
    assert not (tmp_path / "p").exists()


def test_copy_staged_copies_only_valid_regular_files(tmp_path):
    pending, dest = tmp_path / "pending" / "T-001", tmp_path / "ctx" / "brain-staged"
    pending.mkdir(parents=True)
    (pending / "Brief.md").write_text(note("brief"))
    (pending / "Map - Engine.md").write_text(note("engine"))
    (pending / "Notes.md").write_text(note("not an allowed name"))
    (pending / "Log.md").symlink_to(tmp_path / "elsewhere.md")
    (tmp_path / "elsewhere.md").write_text(note("outside"))
    assert brain.copy_staged(pending, dest) == ["Brief.md", "Map - Engine.md"]
    assert (dest / "Brief.md").read_text() == note("brief")
    assert not (dest / "Notes.md").exists()
    assert not (dest / "Log.md").exists()


def test_copy_staged_without_pending_creates_nothing(tmp_path):
    dest = tmp_path / "ctx" / "brain-staged"
    assert brain.copy_staged(tmp_path / "missing", dest) == []
    assert not dest.exists()
    empty = tmp_path / "empty"
    empty.mkdir()
    assert brain.copy_staged(empty, dest) == []
    assert not dest.exists()  # only created when there is something to copy


# ------------------------------------------------------------------ log
def test_log_newest_first_and_roll_over(tmp_path):
    b = tmp_path / "brain"
    brain.after_merge(b, tmp_path / "pending", "T-001", "First", "2026-11-03")
    brain.after_merge(b, tmp_path / "pending", "T-002", "Second\nline", "2026-11-20")
    log = (b / "Log.md").read_text()
    assert log.startswith("---\nupdated: 2026-11-20\n---\n")
    assert log.index("[[T-002]] Second line") < log.index("[[T-001]] First")
    assert not list(b.glob("Log 2*.md"))

    brain.after_merge(b, tmp_path / "pending", "T-003", "Third", "2026-12-01")
    log = (b / "Log.md").read_text()
    assert "[[T-003]]" in log and "T-001" not in log and "T-002" not in log
    archive = (b / "Log 2026-11.md").read_text()
    assert "updated: 2026-12-01" in archive
    assert archive.index("[[T-002]]") < archive.index("[[T-001]]")
    ok, problems = brain.validate([b / "Log.md", b / "Log 2026-11.md"], 60)
    assert problems == []

    # a later roll-over appends to the existing archive
    (b / "Log.md").write_text(note("# Log\n\n- 2026-11-30 [[T-004]] Late"))
    brain.after_merge(b, tmp_path / "pending", "T-005", "Fifth", "2026-12-02")
    archive = (b / "Log 2026-11.md").read_text()
    assert archive.index("[[T-001]]") < archive.index("[[T-004]]")
    assert archive.count("updated:") == 1


def test_after_merge_rejects_bad_ticket_id(tmp_path):
    with pytest.raises(ValueError):
        brain.after_merge(tmp_path / "b", tmp_path / "p", "../x", "t")


# ------------------------------------------------------------------ config
def _write_cfg(tmp_path, extra=""):
    d = tmp_path / "proj"
    d.mkdir()
    (d / "koi.yaml").write_text(f"project:\n  name: p\n  repo: {tmp_path}\n{extra}")
    return d / "koi.yaml"


def test_brain_config_defaults(tmp_path):
    cfg = config_mod.load(_write_cfg(tmp_path))
    assert cfg.brain == config_mod.BrainConfig()
    assert cfg.brain.enabled and cfg.brain.max_note_lines == 60 and cfg.brain.max_context_bytes == 24000
    assert cfg.brain_dir == cfg.dir / "brain"


def test_brain_config_path_expands_home(tmp_path):
    cfg = config_mod.load(_write_cfg(tmp_path, "brain:\n  path: ~/Vault/p\n  max_note_lines: 40\n"))
    assert cfg.brain_dir == Path.home().resolve() / "Vault" / "p"
    assert cfg.brain_dir.is_absolute() and cfg.brain.max_note_lines == 40


def test_brain_config_rejects_unknown_keys(tmp_path):
    with pytest.raises(ValueError):
        config_mod.load(_write_cfg(tmp_path, "brain:\n  colour: red\n"))


def test_template_has_brain_section(tmp_path):
    text = config_template.TEMPLATE.format(name="p", repo=tmp_path, billing="subscription", runner="docker",
                                      work_branch="dev", release_branch="main", auto_merge="false", verify="")
    import yaml
    assert yaml.safe_load(text)["brain"] == {"enabled": True}


# ------------------------------------------------------------------ manual done
def test_mark_done_applies_staged_notes_once(cfg):
    store, board = Store(cfg.db_path), Board(cfg.board_dir)
    board.ensure()
    t = board.create("Hand merged", status="ready_to_merge")
    pending = cfg.brain_pending_dir / t.id
    pending.mkdir(parents=True)
    (pending / "Brief.md").write_text(note("from ticket"))
    assert ops.mark_done(cfg, store, board, t.id, "marked done") == f"{t.id} moved to done"
    assert (cfg.brain_dir / "Brief.md").read_text() == note("from ticket")
    assert not pending.exists()
    ops.mark_done(cfg, store, board, t.id, "marked done")  # again: no second log line
    assert (cfg.brain_dir / "Log.md").read_text().count(f"[[{t.id}]]") == 1


# ------------------------------------------------------------------ append-only, un-stage, tail
DEC = "---\nupdated: 2026-12-01\ntags: [decisions]\n---\n- 2026-12-01 T-001 first\n- 2026-12-02 T-002 second\n"


def _pend(tmp_path, name, text):
    p = tmp_path / "pending"
    p.mkdir(exist_ok=True)
    (p / name).write_text(text)
    return p


def test_partial_decisions_is_appended_never_overwrites(tmp_path):
    b = tmp_path / "b"
    b.mkdir()
    (b / "Decisions.md").write_text(DEC)
    pending = _pend(tmp_path, "Decisions.md", "- 2026-12-09 T-064 new\n")
    assert brain.apply(pending, b, day="2026-12-09") == ["Decisions.md"]
    text = (b / "Decisions.md").read_text()
    assert "T-001 first" in text and "T-002 second" in text
    assert text.rstrip().endswith("- 2026-12-09 T-064 new")
    assert "updated: 2026-12-09" in text and "tags: [decisions]" in text


def test_append_has_no_duplicates_even_for_a_full_old_style_file(tmp_path):
    b = tmp_path / "b"
    b.mkdir()
    (b / "Decisions.md").write_text(DEC)
    full = DEC.replace("updated: 2026-12-01", "updated: 2026-12-09") + "- 2026-12-09 T-064 new\n"
    for _ in range(2):
        brain.apply(_pend(tmp_path, "Decisions.md", full), b, day="2026-12-09")
    text = (b / "Decisions.md").read_text()
    assert text.count("T-001 first") == 1 and text.count("T-064 new") == 1


def test_append_creates_missing_decisions_and_log_inserts_newest_first(tmp_path):
    b = tmp_path / "b"
    brain.apply(_pend(tmp_path, "Decisions.md", "- a\n"), b, day="2026-12-09")
    assert (b / "Decisions.md").read_text().startswith("---\nupdated: 2026-12-09\n---\n- a")
    (b / "Log.md").write_text("---\nupdated: 2026-12-01\n---\n# Log\n\n- 2026-12-01 [[T-001]] old\n")
    brain.apply(_pend(tmp_path, "Log.md", "- 2026-12-05 [[T-009]] newer\n"), b, day="2026-12-09")
    lines = (b / "Log.md").read_text().splitlines()
    assert lines.index("- 2026-12-05 [[T-009]] newer") < lines.index("- 2026-12-01 [[T-001]] old")


def test_check_note_append_only_needs_no_frontmatter_or_link_and_limits_additions():
    assert brain_rules.check_note("Decisions.md", "- one\n", 60) is None
    assert brain_rules.check_note("Decisions.md", "- x\n" * 61, 60)
    assert brain_rules.check_note("Decisions.md", "- TOKEN=abc\n", 60)
    assert brain_rules.check_note("Decisions.md", "- one\n", 60, append_only=()) 


def test_stage_merges_append_only_additions_across_runs(tmp_path):
    out, pending = tmp_path / "out", tmp_path / "p"
    out.mkdir()
    (out / "Decisions.md").write_text("- one\n- two\n")
    brain.stage(out, pending, 60)
    (out / "Decisions.md").write_text("- two\n- three\n")
    staged, problems, _ = brain.stage(out, pending, 60)
    assert staged == ["Decisions.md"] and problems == []
    assert (pending / "Decisions.md").read_text().splitlines() == ["- one", "- two", "- three"]


def test_stage_unstages_with_empty_file_or_delete_marker(tmp_path):
    out, pending = tmp_path / "out", tmp_path / "p"
    out.mkdir()
    (out / "Brief.md").write_text(note())
    (out / "Map - Engine.md").write_text(note())
    brain.stage(out, pending, 60)
    (out / "Brief.md").write_text("  \n")
    (out / "Map - Engine.md").unlink()
    (out / "Map - Engine.md.delete").write_text("")
    (out / "Nope.md.delete").write_text("")
    staged, problems, unstaged = brain.stage(out, pending, 60)
    assert staged == [] and problems == [] and unstaged == ["Brief.md", "Map - Engine.md"]
    assert not pending.exists()


def test_assemble_writes_decisions_tail_but_it_cannot_be_staged(tmp_path):
    b, ctx = tmp_path / "b", tmp_path / "ctx"
    b.mkdir()
    (b / "Brief.md").write_text(note())
    brain.assemble(b, [], ctx, 1000)
    assert not (ctx / "Decisions (tail).md").exists()
    (b / "Decisions.md").write_text("---\nupdated: 2026-12-01\n---\n" + "".join(f"- d{i}\n" for i in range(30)))
    brain.assemble(b, [], ctx, 1000)
    tail = (ctx / "Decisions (tail).md").read_text().splitlines()
    assert tail == [f"- d{i}" for i in range(10, 30)]
    assert not brain.valid_name("Decisions (tail).md")
    out = tmp_path / "out"
    out.mkdir()
    (out / "Decisions (tail).md").write_text("- x\n")
    assert brain.stage(out, tmp_path / "p", 60)[0] == []


def test_append_only_default_config():
    assert config_mod.BrainConfig().append_only == ["Decisions.md", "Log.md"]


# ------------------------------------------------------------------ settle
def _stage(tmp_path, tid, files):
    d = tmp_path / "pending" / tid
    d.mkdir(parents=True)
    for n, t in files.items():
        (d / n).write_text(t)
    return d


def test_settle_done_appends_and_logs_once(tmp_path):
    b = tmp_path / "brain"
    d = _stage(tmp_path, "T-039", {"Decisions.md": "- 2026-12-03 T-039 chose x\n"})
    a, sk = brain.settle(b, tmp_path / "pending", "T-039", "Parent", "done", "2026-12-04")
    assert a == ["Decisions.md"] and sk == [] and not d.exists()
    assert "chose x" in (b / "Decisions.md").read_text()
    assert (b / "Log.md").read_text().count("[[T-039]] Parent (done via its parts)") == 1
    _stage(tmp_path, "T-039", {"Decisions.md": "- 2026-12-03 T-039 chose x\n"})
    brain.settle(b, tmp_path / "pending", "T-039", "Parent", "done", "2026-12-05")
    assert (b / "Log.md").read_text().count("[[T-039]]") == 1
    assert (b / "Decisions.md").read_text().count("chose x") == 1


def test_settle_stale_whole_file_never_overwrites(tmp_path):
    b = tmp_path / "brain"
    b.mkdir()
    (b / "Map - X.md").write_text(note("live"))
    _stage(tmp_path, "T-039", {"Map - X.md": note("stale"), "Brief.md": note("new brief")})
    a, sk = brain.settle(b, tmp_path / "pending", "T-039", "P", "done")
    assert sk == ["Map - X.md"] and a == ["Brief.md"]
    assert (b / "Map - X.md").read_text() == note("live")
    assert (b / "Brief.md").read_text() == note("new brief")


def test_settle_dropped_changes_nothing(tmp_path):
    b = tmp_path / "brain"
    d = _stage(tmp_path, "T-040", {"Brief.md": note("x"), "Log.md": "- a [[T-040]]\n"})
    a, sk = brain.settle(b, tmp_path / "pending", "T-040", "P", "dropped")
    assert a == [] and sorted(sk) == ["Brief.md", "Log.md"] and not d.exists() and not b.exists()


def test_settle_rejects_bad_id(tmp_path):
    with pytest.raises(ValueError):
        brain.settle(tmp_path / "b", tmp_path / "p", "../x", "t", "done")
    other = _stage(tmp_path, "T-001", {"Brief.md": note("x")})
    for bad in ("", "."):
        with pytest.raises(ValueError):
            brain.settle(tmp_path / "b", tmp_path / "pending", bad, "t", "done")
    assert other.is_dir()


def test_settle_rejects_unfinished_status(tmp_path):
    b = tmp_path / "brain"
    d = _stage(tmp_path, "T-041", {"Brief.md": note("x")})
    for bad in ("review", "running", "todo", "Done", ""):
        with pytest.raises(ValueError):
            brain.settle(b, tmp_path / "pending", "T-041", "P", bad)
    assert (d / "Brief.md").is_file() and not b.exists()


def test_ops_settle_brain_unfinished_keeps_folder(cfg):
    store, board = Store(cfg.db_path), Board(cfg.board_dir)
    board.ensure()
    t = board.create("Live", status="review")
    pend = cfg.brain_pending_dir / t.id
    pend.mkdir(parents=True)
    (pend / "Brief.md").write_text(note("staged"))
    ops_brain.settle_brain(cfg, store, board.get(t.id))  # never raises
    assert (pend / "Brief.md").is_file()
    assert any(e["kind"] == "brain_error" for e in store.events(limit=50))


def test_ops_settle_brain(cfg):
    store, board = Store(cfg.db_path), Board(cfg.board_dir)
    board.ensure()
    t = board.create("Parent", status="done")
    (cfg.brain_dir).mkdir(parents=True)
    (cfg.brain_dir / "Brief.md").write_text(note("live"))
    pend = cfg.brain_pending_dir / t.id
    pend.mkdir(parents=True)
    (pend / "Brief.md").write_text(note("stale"))
    ops_brain.settle_brain(cfg, store, board.get(t.id))
    assert (cfg.brain_dir / "Brief.md").read_text() == note("live")
    assert not (cfg.brain_pending_dir / t.id).exists()
    assert any(e["kind"] == "brain_skipped" for e in store.events(limit=50))
    cfg.brain.enabled = False
    ops_brain.settle_brain(cfg, store, board.get(t.id))  # no-op, no raise


def test_split_note_names_and_check_size():
    for ok in ("Map - Engine - Scheduler.md", "Map - " + "a" * 150 + ".md", "Brief - Goals.md",
               "Log 2026-11.md", "Log 2026-11 part 2.md", "Decisions 2026-11.md", "Decisions 2026-01 part 12.md"):
        assert brain.valid_name(ok), ok
    for bad in ("Map - " + "a" * 151 + ".md", "Brief - .md", "Log 2026-13.md", "Log 2026-11 part x.md",
                "Decisions 2026-00.md", "Brief -/x.md"):
        assert not brain.valid_name(bad), bad
    big = "---\nupdated: 2026-12-01\n---\n[[Map]]\n" + "x\n" * 80
    assert "lines" in brain_rules.check_note("Map - X.md", big, 60)
    assert brain_rules.check_note("Map - X.md", big, 60, check_size=False) is None


def _long_note(n=80):
    return "---\nupdated: 2026-12-01\ntags: [x]\n---\n# Engine\n\n" + "".join(f"- fact {i} [[Map]]\n" for i in range(n))


def test_stage_splits_oversize_note_instead_of_rejecting(tmp_path):
    out, pending, live = tmp_path / "out", tmp_path / "pending", tmp_path / "live"
    out.mkdir(), live.mkdir()
    (live / "Map - Engine - Part 1.md").write_text("live\n")
    (out / "Map - Engine.md").write_text(_long_note())
    splits: list = []
    staged, problems, _ = brain.stage(out, pending, 60, brain_dir=live, splits=splits)
    assert problems == []
    assert staged[0] == "Map - Engine.md" and len(staged) > 1
    assert "Map - Engine - Part 1.md" not in staged  # never overwrites a live note
    assert all(len((pending / n).read_text().splitlines()) <= 60 for n in staged)
    assert len(splits) == 1 and splits[0].startswith("Map - Engine: split into")
    text = "".join((pending / n).read_text() for n in staged)
    assert all(f"- fact {i} [[Map]]" in text for i in range(80))


def test_stage_still_rejects_other_problems_for_big_notes(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "Map - Engine.md").write_text("no frontmatter\n" * 90)
    staged, problems, _ = brain.stage(out, tmp_path / "p", 60)
    assert staged == [] and problems


def test_assemble_copies_area_sub_notes_not_archives(tmp_path):
    b, dest = tmp_path / "b", tmp_path / "d"
    b.mkdir()
    for n in ("Brief", "Map", "Map - Engine", "Map - Engine - Part 1", "Map - Other - Part 1",
              "Log 2026-11", "Brief - Extra", "Map - Index - A"):
        (b / f"{n}.md").write_text("---\nupdated: 2026-12-01\n---\nx [[Map]]\n")
    got = brain.assemble(b, ["Engine"], dest, 100000)
    assert set(got) == {"Brief.md", "Map.md", "Map - Engine.md", "Map - Engine - Part 1.md",
                        "Brief - Extra.md", "Map - Index - A.md"}


def test_after_merge_archives_log_with_max_lines(tmp_path):
    b = tmp_path / "b"
    b.mkdir()
    entries = "".join(f"- 2026-{m:02d}-01 [[T-{m}]] entry\n" for m in (12,) for _ in range(75))
    (b / "Log.md").write_text("---\nupdated: 2026-12-01\n---\n# Log\n\n" + entries)
    archived: list = []
    brain.after_merge(b, tmp_path / "pend", "T-9", "Title", day="2026-12-20", max_lines=60, archived=archived)
    assert archived and any(p.name.startswith("Log 2026-") for p in b.glob("Log *.md"))
    assert len((b / "Log.md").read_text().splitlines()) <= 60
    assert "T-9" in (b / "Log.md").read_text()


def test_restage_replaces_earlier_sub_notes(tmp_path):
    out, pending = tmp_path / "out", tmp_path / "pending"
    out.mkdir()
    (out / "Map - Engine.md").write_text(_long_note())
    first, _, _ = brain.stage(out, pending, 60)
    second, _, _ = brain.stage(out, pending, 60)
    assert sorted(first) == sorted(second)
    assert sorted(p.name for p in pending.glob("*.md")) == sorted(first)
    (out / "Map - Engine.md").write_text(_long_note(5))  # fits now: old sub-notes go
    brain.stage(out, pending, 60)
    assert [p.name for p in pending.glob("*.md")] == ["Map - Engine.md"]


def test_apply_replaces_live_sub_notes_of_a_resplit(tmp_path):
    out, pending, live = tmp_path / "out", tmp_path / "pending", tmp_path / "live"
    out.mkdir(), live.mkdir()
    (out / "Map - Engine.md").write_text(_long_note())
    staged, _, _ = brain.stage(out, pending, 60, brain_dir=live)
    brain.apply(pending, live)
    (out / "Map - Engine.md").write_text(_long_note(90))
    staged2, _, _ = brain.stage(out, pending, 60, brain_dir=live)
    brain.apply(pending, live)
    assert sorted(p.name for p in live.glob("*.md")) == sorted(staged2)
    assert not any("Part 1 2" in p.name for p in live.glob("*.md"))


def test_after_merge_archives_decisions_with_max_lines(tmp_path):
    b = tmp_path / "b"
    b.mkdir()
    entries = "".join(f"- 2026-12-01 [[T-{i}]] decision {i}\n" for i in range(75))
    (b / "Decisions.md").write_text("# Decisions\n\n" + entries)
    archived: list = []
    brain.after_merge(b, tmp_path / "pend", "T-9", "Title", day="2026-12-20", max_lines=60, archived=archived)
    assert any(a.startswith("Decisions:") for a in archived)
    assert len((b / "Decisions.md").read_text().splitlines()) <= 60
    assert len(list(b.glob("Decisions *.md"))) >= 1


def _small_note(title="Map"):
    return f"---\nupdated: 2026-12-01\n---\n# {title}\n\n- see [[Map - Engine]]\n"


def test_sibling_stem_keeps_other_notes_sub_notes_on_stage_and_apply(tmp_path):
    out, pending, live = tmp_path / "out", tmp_path / "pending", tmp_path / "live"
    out.mkdir(), live.mkdir()
    (out / "Map - Engine.md").write_text(_long_note())
    staged, _, _ = brain.stage(out, pending, 60, brain_dir=live)
    subs = [n for n in staged if n.startswith("Map - Engine - ")]
    assert subs
    (out / "Map.md").write_text(_small_note())  # a later run of the ticket writes a small Map.md
    brain.stage(out, pending, 60, brain_dir=live)
    assert all((pending / n).is_file() for n in subs)  # Map's stage did not drop Map - Engine's subs
    brain.apply(pending, live)
    assert all((live / n).is_file() for n in subs)
    (out / "Map - Engine.md").unlink()
    brain.stage(out, pending, 60, brain_dir=live)  # only Map.md this time
    brain.apply(pending, live)
    assert all((live / n).is_file() for n in subs)  # applying Map.md keeps live Map - Engine subs
    assert brain_rules.broken_links(live) == []


def test_own_subnotes_follows_up_chain_to_grandchildren(tmp_path):
    d = tmp_path / "b"
    d.mkdir()
    front = "---\ntags: [split]\nupdated: 2026-12-01\n---\n"
    (d / "Map - Engine - Part 1.md").write_text(front + "# x\nUp: [[Map - Engine]]\n")
    (d / "Map - Engine - Part 1 - A.md").write_text(front + "# y\nUp: [[Map - Engine - Part 1]]\n")
    (d / "Map - Engine - Other.md").write_text(front + "# z\nUp: [[Brief]]\n")  # Up: points elsewhere
    got = sorted(p.name for p in brain._own_subnotes("Map - Engine", d))
    assert got == ["Map - Engine - Part 1 - A.md", "Map - Engine - Part 1.md"]
    assert brain._own_subnotes("Map", d) == []  # prefix match alone is not enough


def test_links_in_code_are_not_broken(tmp_path):
    (tmp_path / "Map.md").write_text(note(
        "`Up: [[stem]]` and ``a ` [[two]]`` then [[Real]]\n```md\n[[fenced]]\n~~~\n[[still]]\n```\n"
        "~~~\n[[tilde]]\n~~~\n[[After]] a lone ` tick [[Lone]]\n```x``` [[Inline]]"))
    assert brain_rules.broken_links(tmp_path) == [
        "Map: [[Real]]", "Map: [[After]]", "Map: [[Lone]]", "Map: [[Inline]]"]
