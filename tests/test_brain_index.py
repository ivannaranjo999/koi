"""The generated index of the brain."""

import re

from engine_helpers import happy_agent, make_engine, run_until_quiet

from koi import brain, brain_index, brain_rules, prompts

FRONT = "---\nupdated: 2027-01-01\ntags: [x]\n---\n"


def note(body: str) -> str:
    return FRONT + body + "\n"


def test_one_line_per_area_without_sub_notes_and_index_notes():
    notes = {
        "Map.md": note("# Map\n- [[Map - Index - Areas]]: - [[Map - Web]]: x"),
        "Map - Index - Areas.md": note("- [[Map - Engine]]: the state machine. More text: [[Map - Web]]."),
        "Map - Index - Other modules.md": note("# Other"),
        "Map - Engine.md": note("# Engine\nNot used: the list line wins."),
        "Map - Engine - Files.md": note("| path | purpose |"),
        "Map - Web.md": note("# Web\n\nUp: [[Map]]\n| a | b |\n- item\nThe dashboard of [[Map - Engine|koi]] (T-12)."),
        "Map - CI - Host.md": note("Results of the host, see [[T-591]] and T-592."),  # no `Map - CI`: its own area
        "Map - Empty.md": note("## Only a heading\nFrame and routing: [[Map - Web]]."),
    }
    lines = brain_index.build(notes).splitlines()
    assert [ln for ln in lines if ln.startswith("- ")] == [
        "- Map - CI - Host: Results of the host, see and",
        "- Map - Empty",
        "- Map - Engine: the state machine",
        "- Map - Web: The dashboard of koi",
    ]
    assert "Map - Index - Other modules*" in "\n".join(lines)


def test_200_areas_stay_within_the_limit_with_evenly_shortened_purposes():
    notes = {f"Map - Area {i:03}.md": note("what this area is for, in quite a few more words than fit (T-1) " * 3)
             for i in range(200)}
    index = brain_index.build(notes)
    lines = [ln for ln in index.splitlines() if ln.startswith("- ")]
    assert len(index.encode()) <= brain_index.MAX_BYTES
    assert len(lines) == 200
    assert len({ln.split(": ", 1)[1] for ln in lines}) == 1 and lines[0].endswith("…")
    assert not re.search(r"T-\d|\|", index)


def test_names_alone_over_the_limit_end_with_a_count():
    notes = {f"Map - {'long area name ' * 5}{i:03}.md": note("purpose") for i in range(200)}
    index = brain_index.build(notes)
    lines = index.splitlines()
    shown = sum(ln.startswith("- ") for ln in lines)
    assert len(index.encode()) <= brain_index.MAX_BYTES
    assert lines[-1] == f"{200 - shown} more: grep ctx/brain/"


def test_assemble_writes_the_index_which_cannot_be_staged(tmp_path):
    b, ctx, out = tmp_path / "b", tmp_path / "ctx", tmp_path / "out"
    b.mkdir()
    out.mkdir()
    (b / "Brief.md").write_text(note("[[Map]]"))
    assert brain.assemble(b, ctx) == ["Brief.md"]
    assert not (ctx / brain_index.INDEX_NAME).exists()  # no map notes: no index
    (b / "Map - Engine.md").write_text(note("The engine. [[Map]]"))
    brain.assemble(b, ctx)
    assert "- Map - Engine: The engine\n" in (ctx / brain_index.INDEX_NAME).read_text()
    assert not brain_rules.valid_name(brain_index.INDEX_NAME)
    (out / brain_index.INDEX_NAME).write_text(note("[[Map]]"))
    staged, problems, _ = brain.stage(out, tmp_path / "pending", 60)
    assert not staged and "not an allowed note name" in problems[0]


def test_prompt_names_map_without_an_index():
    def text(index):
        return prompts.user_prompt("builder", "T-1", "/r", [], False, None, False, has_brain=True,
                                   has_brain_index=index)

    assert "read Brief.md and Map.md first" in text(False)
    assert "read Brief.md and Index (generated).md first" in text(True)


def _run(cfg):
    seen = []

    def agent(role, spec):
        seen.append((spec.workdir / "ctx" / "prompt.md").read_text())
        happy_agent(role, spec)

    e = make_engine(cfg, agent)
    t = e.board.create("Add feature")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "ready_to_merge"
    return seen[0]


def test_a_brain_with_only_a_brief_starts_a_run(cfg):
    cfg.brain_dir.mkdir()
    (cfg.brain_dir / "Brief.md").write_text(note("A project. [[Map]]"))
    assert "read Brief.md and Map.md first" in _run(cfg)


def test_a_project_without_a_brain_starts_a_run(cfg):
    assert "Index (generated)" not in _run(cfg)
