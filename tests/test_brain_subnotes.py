"""An update of a split note deletes only the sub-notes it no longer links (`brain._replaced`)."""
import pytest

from koi import brain, brain_rules

INDEX = "Map - Brain"
FILES = "Map - Brain - Files"
PART = "Map - Brain - Files - Files"
STATUS = "Map - Brain - Status"


def _note(title, body, up=None):
    tags, up_line = ("[koi, split]", f"Up: [[{up}]]\n") if up else ("[koi]", "")
    return f"---\ntags: {tags}\nupdated: 2026-12-01\n---\n# {title}\n{up_line}\n{body}\n"


def _tree(d):
    d.mkdir()
    (d / f"{INDEX}.md").write_text(_note(INDEX, f"## Sub-notes\n- [[{FILES}]]\n- [[{STATUS}]]"))
    (d / f"{FILES}.md").write_text(_note(FILES, f"## Sub-notes\n- [[{PART}]]", INDEX))
    (d / f"{PART}.md").write_text(_note(PART, "old table", FILES))
    (d / f"{STATUS}.md").write_text(_note(STATUS, "old status", INDEX))
    return d


def _stems(d):
    return sorted(p.stem for p in d.glob("*.md"))


@pytest.fixture
def dirs(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    return out, tmp_path / "pending", _tree(tmp_path / "live")


def _merge(dirs):
    out, pending, live = dirs
    brain.stage(out, pending, 60, brain_dir=live)
    brain.apply(pending, live)
    return live


def test_index_only_update_keeps_every_linked_level(dirs):
    (dirs[0] / f"{INDEX}.md").write_text(_note(INDEX, f"New intro.\n- [[{FILES}]]\n- [[{STATUS}]]"))
    live = _merge(dirs)
    assert _stems(live) == [INDEX, FILES, PART, STATUS]
    assert brain_rules.broken_links(live) == []


def test_index_and_deepest_note_updated_keep_the_note_between(dirs):
    """The case of T-583: the middle note went, its index and its part both kept linking it."""
    (dirs[0] / f"{INDEX}.md").write_text(_note(INDEX, f"- [[{FILES}]]\n- [[{STATUS}]]"))
    (dirs[0] / f"{PART}.md").write_text(_note(PART, "new table", FILES))
    live = _merge(dirs)
    assert _stems(live) == [INDEX, FILES, PART, STATUS]
    assert "new table" in (live / f"{PART}.md").read_text()
    assert brain_rules.broken_links(live) == []


def test_sub_notes_without_a_link_still_go(dirs):
    (dirs[0] / f"{INDEX}.md").write_text(_note(INDEX, f"- [[{STATUS}]]\n- `[[{FILES}]]` in code is no link"))
    live = _merge(dirs)
    assert _stems(live) == [INDEX, STATUS]


def test_later_run_of_the_ticket_keeps_linked_staged_sub_notes(tmp_path):
    out, pending = tmp_path / "out", _tree(tmp_path / "pending")
    out.mkdir()
    (out / f"{INDEX}.md").write_text(_note(INDEX, f"- [[{FILES}]]"))
    brain.stage(out, pending, 60)
    assert _stems(pending) == [INDEX, FILES, PART]


def test_new_split_does_not_overwrite_a_sub_note_it_still_links(dirs):
    sections = "\n".join(f"## {h}\n" + "\n".join(f"- {h} {i}" for i in range(40)) for h in ("Status", "More"))
    (dirs[0] / f"{INDEX}.md").write_text(_note(INDEX, f"- [[{STATUS}]]\n{sections}"))
    live = _merge(dirs)
    assert "old status" in (live / f"{STATUS}.md").read_text()
    assert "Status 39" in (live / f"{STATUS} 2.md").read_text()
    assert brain_rules.broken_links(live) == []
