"""Links to missing notes: gone with a note koi deleted itself, reported when the note was lost (T-683)."""
import datetime as dt

from koi import autoideas, brain, brainlinks, brainmaint as bm, ops_brain
from koi.store import Store

from test_brain_subnotes import FILES, INDEX, PART, STATUS, _merge, _note, _stems, dirs  # noqa: F401

DAY = "2027-01-01"


def _live(dirs):  # noqa: F811
    """After a merge whose index links only Status: koi deleted Files and Part. Core links them and a lost note."""
    (dirs[2] / "Map - Core.md").write_text(_note(
        "Map - Core", f"- [[{FILES}]]: the files\n- [[{STATUS}]]: see [[{FILES}]]\n- parts ([[{PART}]], T-1), ([[{PART}]])\n"
        f"- `[[{FILES}]]` and [[{PART}#Top|the part]]\n- [[{FILES}]] has\n  - a nested line\n- [[Map - Lost]]: knowledge\n"
        f"```\n- [[{FILES}]]\n```"))
    (dirs[0] / f"{INDEX}.md").write_text(_note(INDEX, f"- [[{STATUS}]]"))
    return _merge(dirs)


def test_link_to_a_note_koi_deleted_goes_and_a_lost_one_stays(dirs, tmp_path):  # noqa: F811
    live = _live(dirs)
    assert brainlinks.removed(live) == {FILES, PART}
    assert brainlinks.lost(live) == ["Map - Core: [[Map - Lost]]"]
    assert brainlinks.drop_links(live, DAY) == [f"Map - Core: removed the link to {FILES}",
                                                f"Map - Core: removed the link to {PART}"]
    text = (live / "Map - Core.md").read_text()
    assert f"updated: {DAY}" in text
    assert text.split("# Map - Core\n\n")[1] == (
        f"- [[{STATUS}]]: see {FILES}\n- parts ({PART}, T-1),\n- `[[{FILES}]]` and the part\n- {FILES} has\n"
        f"  - a nested line\n- [[Map - Lost]]: knowledge\n```\n- [[{FILES}]]\n```\n")
    assert brainlinks.drop_links(live, DAY) == []
    assert bm.attention(bm.check(live, tmp_path, 60)) == ["lost note: Map - Core: [[Map - Lost]]"]


def test_merge_warning_and_attention_word_a_lost_note_the_same(cfg, tmp_path):
    cfg.brain_dir.mkdir(parents=True, exist_ok=True)
    (cfg.brain_dir / "Map.md").write_text("---\nupdated: 2026-01-01\n---\n[[Map - A]]\n")
    store = Store(tmp_path / "koi.db")
    ops_brain._brain_warnings(cfg, store, "T-1")
    warned = [e["message"] for e in store.events() if e["kind"] == "brain_warning"]
    assert warned == bm.attention(bm.check(cfg.brain_dir, tmp_path, 60))


def test_up_line_to_a_deleted_note_goes(dirs):  # noqa: F811
    live = _live(dirs)
    (live / "Map - Extra.md").write_text(_note("Map - Extra", f"text [[{STATUS}]]", FILES))
    brainlinks.drop_links(live, DAY)
    text = (live / "Map - Extra.md").read_text()
    assert "Up:" not in text and f"text [[{STATUS}]]" in text


def test_log_and_decisions_stay_as_written(dirs):  # noqa: F811
    live = _live(dirs)
    line = f"- 2026-12-01 split [[{FILES}]]\n"
    (live / "Decisions.md").write_text(line)
    brainlinks.drop_links(live, DAY)
    assert (live / "Decisions.md").read_text() == line
    assert not [n for n in brainlinks.lost(live) if n.startswith("Decisions")]


def test_note_that_was_created_again_and_then_lost_is_reported(dirs, tmp_path):  # noqa: F811
    live = _live(dirs)
    pending = tmp_path / "again"
    pending.mkdir()
    (pending / f"{FILES}.md").write_text(_note(FILES, "[[Map]]"))
    brain.apply(pending, live)
    assert (live / brainlinks.RECORD).read_text() == f"{PART}\n"
    (live / f"{FILES}.md").unlink()
    assert f"Map - Core: [[{FILES}]]" in brainlinks.lost(live)


def test_record_is_never_copied_into_a_run(dirs, tmp_path):  # noqa: F811
    live = _live(dirs)
    brain.assemble(live, tmp_path / "ctx")
    assert (live / brainlinks.RECORD).is_file()
    assert sorted(p.name for p in (tmp_path / "ctx").iterdir()) == sorted(["Index (generated).md", *(f"{s}.md" for s in _stems(live))])


def test_lost_notes_are_one_finding_with_a_stable_key():
    one = autoideas.brain_findings(["Map: [[Map - A]]", "Map - Core: [[Map - A]]", "Log: [[Map - B]]"], [])
    two = autoideas.brain_findings(["Map: [[Map - A]]", "Map: [[Map - B]]"], [])
    assert [(f.key, f.title) for f in one + two] == [("brain:lost-notes", "Restore a lost brain note"),
                                                     ("brain:lost-notes", "Restore 2 lost brain notes")]
    assert one[0].detail == "- Map: [[Map - A]]\n- Map - Core: [[Map - A]]"
    assert autoideas.brain_findings([], []) == []


def test_engine_files_one_ticket_for_all_lost_notes(cfg):
    from test_engine import make_engine
    e = make_engine(cfg, lambda *a, **k: None)
    cfg.brain_dir.mkdir(parents=True, exist_ok=True)
    (cfg.brain_dir / "Map.md").write_text("---\nupdated: 2026-01-01\n---\n[[Map - A]] [[Map - B]]\n")
    found = e._brain_signals(dt.datetime.now(dt.timezone.utc))
    assert len(found) == 1 and e.file_ideas(found)[0] is not None
    (cfg.brain_dir / "Map.md").write_text("---\nupdated: 2026-01-01\n---\n[[Map - A]] [[Map - C]]\n")
    assert e.file_ideas(e._brain_signals(dt.datetime.now(dt.timezone.utc))) == [None]
    out = e.brain_housekeeping(force=True)
    assert out and out["attention"] == ["lost note: Map: [[Map - A]]", "lost note: Map: [[Map - C]]"]
