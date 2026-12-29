"""brainsplit: split oversize notes, archive append-only notes, fix section links (no content lost)."""
from collections import Counter

from koi import brain, brain_rules, brainsplit

DAY = "2026-12-20"
FRONT = "---\ntags: [koi, engine]\nupdated: 2026-12-01\n---\n"


def _body(text):
    return brain._split_frontmatter(text)[1].splitlines()


def _nonblank(texts):
    return Counter(ln for t in texts for ln in _body(t) if ln.strip())


def _check_all(out, limit=60):
    for nm, t in out.items():
        assert brain.valid_name(nm), nm
        assert brain_rules.check_note(nm, t, limit) is None, (nm, brain_rules.check_note(nm, t, limit))


def _engine(sections=4, per=17, sub=None):
    lines = [FRONT.rstrip("\n"), "# Engine", "See [[Map]].", ""]
    for i in range(sections):
        lines.append(f"## Section {i}")
        lines += [f"line {i}-{j}" for j in range(per)]
        if sub == i:
            lines.append("### Deep one")
            lines += [f"deep a{j}" for j in range(30)]
            lines.append("### Deep two")
            lines += [f"deep b{j}" for j in range(30)]
    return "\n".join(lines) + "\n"


def _orig_counter(text):
    return Counter(ln for ln in _body(text) if ln.strip())


def test_small_note_unchanged():
    t = _engine(1, 3)
    assert brainsplit.split_note("Map - Engine.md", t, 60, DAY) == {"Map - Engine.md": t}


def test_split_four_sections_keeps_every_line():
    t = _engine()
    assert brain._split_frontmatter(t)[1].count("\n") + 4 > 60
    out = brainsplit.split_note("Map - Engine.md", t, 60, DAY)
    names = list(out)
    assert names[0] == "Map - Engine.md" and len(names) == 5
    _check_all(out)
    assert "## Sub-notes" in out[names[0]] and "[[Map - Engine - Section 0]]" in out[names[0]]
    got = _nonblank(out.values())
    orig = _orig_counter(t)
    assert all(got[k] >= v for k, v in orig.items())
    for ln in orig:  # sections appear in exactly one note (index lines excluded)
        if ln.startswith("line "):
            assert sum(ln in _body(x) for x in out.values()) == 1
    sub = out["Map - Engine - Section 1.md"]
    assert "Up: [[Map - Engine]]" in sub and "tags: [koi, engine, split]" in sub and "# Map - Engine: Section 1" in sub


def test_second_level_split():
    t = _engine(sub=1)
    out = brainsplit.split_note("Map - Engine.md", t, 60, DAY)
    _check_all(out)
    assert "Map - Engine - Section 1 - Deep one.md" in out
    assert "deep a0" in out["Map - Engine - Section 1 - Deep one.md"]
    assert "Up: [[Map - Engine - Section 1]]" in out["Map - Engine - Section 1 - Deep one.md"]


def test_table_cut_repeats_header():
    rows = [f"| r{i} | v{i} |" for i in range(70)]
    t = FRONT + "# Big\nSee [[Map]].\n\n## Table\n| a | b |\n| --- | --- |\n" + "\n".join(rows) + "\n"
    out = brainsplit.split_note("Map - Big.md", t, 60, DAY)
    _check_all(out)
    parts = [t for n, t in out.items() if "Part" in n]
    assert len(parts) >= 2
    for p in parts:
        assert "| a | b |" in p and "| --- | --- |" in p
    got = Counter(ln for t in out.values() for ln in _body(t))
    assert all(got[r] == 1 for r in rows)


def test_name_clash_adds_number():
    out = brainsplit.split_note("Map - Engine.md", _engine(), 60, DAY, taken=["Map - Engine - Section 0.md"])
    assert "Map - Engine - Section 0.md" not in out
    assert "Map - Engine - Section 0 2.md" in out
    _check_all(out)


def test_sub_name_rules():
    assert brainsplit.sub_name("Map", "Intro!", ()) == "Map - Index - Intro.md"
    assert brainsplit.sub_name("Brief", "Goals", ()) == "Brief - Goals.md"
    assert brainsplit.sub_name("Map - X", "???", (), 3) == "Map - X - Part 3.md"
    assert brainsplit.sub_name("Map - X", "A", ["map - x - a.md"]) == "Map - X - A 2.md"
    long = brainsplit.sub_name("Map - X", "w" * 100, ())
    assert len(long) <= len("Map - X - ") + 40 + 3
    deep = "Map - " + "n" * 148
    assert brain.valid_name(brainsplit.sub_name(deep, "Heading", ()))


def test_resplit_existing_index_keeps_links_without_duplicates():
    t = _engine()
    out = brainsplit.split_note("Map - Engine.md", t, 60, DAY)
    idx = out["Map - Engine.md"]
    idx2 = idx.replace("## Section", "## Sec") + "".join(f"- [[Extra {i}]]: more\n" for i in range(70))
    out2 = brainsplit.split_note("Map - Engine.md", idx2, 60, DAY, taken=list(out))
    _check_all(out2)
    all_text = "\n".join(out2.values())
    for i in range(70):
        assert sum(f"- [[Extra {i}]]: more" in _body(x) for x in out2.values()) == 1


def test_big_preamble_becomes_overview():
    t = FRONT + "# Brief\nSee [[Map]].\n" + "\n".join(f"intro {i}" for i in range(30)) + "\n## A\n" + \
        "\n".join(f"a{i}" for i in range(40)) + "\n"
    out = brainsplit.split_note("Brief.md", t, 40, DAY)
    _check_all(out, 40)
    assert "Brief - Overview.md" in out and "Brief - A.md" in out


def test_no_headings_cut_at_blank_lines_and_small_limit_clamped():
    paras = "\n\n".join("\n".join(f"p{i} l{j}" for j in range(5)) for i in range(30))
    t = FRONT + "# Flat\nSee [[Map]].\n" + paras + "\n"
    out = brainsplit.split_note("Map - Flat.md", t, 5, DAY)  # clamped to 20
    _check_all(out, 20)
    got = Counter(ln for x in out.values() for ln in _body(x))
    assert all(got[f"p{i} l{j}"] == 1 for i in range(30) for j in range(5))


def test_many_sections_group_links():
    t = FRONT + "# Many\nSee [[Map]].\n" + "".join(f"## S{i}\nbody {i}\n" for i in range(120))
    out = brainsplit.split_note("Map - Many.md", t, 30, DAY)
    _check_all(out, 30)
    assert any("Part" in n for n in out)
    assert sum(1 for x in out.values() for ln in _body(x) if ln.startswith("body ")) == 120


# --- archive ---------------------------------------------------------------

def _log(n=274):
    lines = ["# Log", ""]
    for i in range(n - 2):
        month = 12 - (i // 60)
        lines.append(f"- 2026-{month:02d}-{(i % 28) + 1:02d} [[T-{i}]] entry {i}")
    return "---\ntags: [log]\nupdated: 2026-12-01\n---\n" + "\n".join(lines) + "\n"


def _decisions(n=202):
    lines = [f"- 2026-{(i // 50) + 9:02d}-{(i % 28) + 1:02d} decision {i}" + ("\n  more" if i % 7 == 0 else "")
             for i in range(n)]
    return "\n".join(lines[:n]) + "\n"


def test_archive_log(tmp_path):
    (tmp_path / "Log.md").write_text(_log())
    before = [ln for ln in _body(_log()) if ln.startswith("- ")]
    written = brainsplit.archive(tmp_path, "Log.md", 60, DAY)
    assert written and all(brain.valid_name(n) for n in written)
    log = (tmp_path / "Log.md").read_text()
    assert brain._split_frontmatter(log)[1].count("\n") + 4 <= 60
    assert "Older entries: [[" in log and "entry 0\n" in log and "entry 273" not in log
    after = [ln for ln in _body(log) if ln.startswith("- ")]
    for f in tmp_path.glob("Log 20*.md"):
        t = f.read_text()
        assert brain_rules.check_note(f.name, t, 60) is None
        after += [ln for ln in _body(t) if ln.startswith("- ")]
    assert Counter(after) == Counter(before)
    assert any("part 2" in n for n in written)
    assert any(f"Older: [[Log 2026-" in (tmp_path / n).read_text() for n in written)
    snap = {f.name: f.read_text() for f in tmp_path.glob("*.md")}
    assert brainsplit.archive(tmp_path, "Log.md", 60, DAY) == []
    assert {f.name: f.read_text() for f in tmp_path.glob("*.md")} == snap
    assert brain_rules.broken_links(tmp_path) == []


def test_archive_decisions_newest_last(tmp_path):
    (tmp_path / "Decisions.md").write_text(_decisions())
    written = brainsplit.archive(tmp_path, "Decisions.md", 60, DAY)
    assert written
    dec = (tmp_path / "Decisions.md").read_text()
    assert "decision 201" in dec and "decision 0\n" not in dec and "Older entries: [[Decisions 20" in dec
    assert len(dec.splitlines()) <= 60
    lines = [ln for ln in _body(dec) if ln.strip() and not ln.startswith("Older")]
    for n in written:
        t = (tmp_path / n).read_text()
        assert brain_rules.check_note(n, t, 60) is None
        lines += [ln for ln in _body(t) if ln.strip() and not ln.startswith(("#", "Older"))]
    assert Counter(lines) == Counter(ln for ln in _decisions().splitlines() if ln.strip())
    snap = {f.name: f.read_text() for f in tmp_path.glob("*.md")}
    assert brainsplit.archive(tmp_path, "Decisions.md", 60, DAY) == []
    assert {f.name: f.read_text() for f in tmp_path.glob("*.md")} == snap


def test_archive_merges_into_existing_month(tmp_path):
    (tmp_path / "Log 2026-10.md").write_text(
        "---\nupdated: 2026-11-01\n---\n# Log 2026-10\n\n- 2026-10-02 [[T-1]] old\n")
    lines = ["# Log", ""] + [f"- 2026-12-{(i % 28) + 1:02d} [[T-{i}]] n{i}" for i in range(40)] + \
        [f"- 2026-10-{(i % 28) + 1:02d} [[T-{i}]] e{i}" for i in range(30)]
    (tmp_path / "Log.md").write_text(FRONT + "\n".join(lines) + "\n")
    brainsplit.archive(tmp_path, "Log.md", 60, DAY)
    arch = (tmp_path / "Log 2026-10.md").read_text()
    assert "T-1]] old" in arch and "e29\n" in arch
    assert arch.index("e29") < arch.index("old")  # newer entries first


def test_archive_noop_and_wrong_names(tmp_path):
    (tmp_path / "Log.md").write_text("---\nupdated: 2026-12-01\n---\n# Log\n- 2026-12-01 x\n")
    assert brainsplit.archive(tmp_path, "Log.md", 60, DAY) == []
    assert brainsplit.archive(tmp_path, "Map.md", 60, DAY) == []
    assert brainsplit.archive(tmp_path, "Decisions.md", 60, DAY) == []


# --- links -----------------------------------------------------------------

def test_fix_section_links(tmp_path):
    t = _engine()
    for nm, x in brainsplit.split_note("Map - Engine.md", t, 60, DAY).items():
        (tmp_path / nm).write_text(x)
    (tmp_path / "Map.md").write_text(
        FRONT + "# Map\n[[Map - Engine#Section 2]] and [[Map - Engine#section 3|three]] and "
        "[[Map - Engine#Nope]] and [[T-1]] and [[Map - Engine]]\n")
    ch = brainsplit.fix_section_links(tmp_path)
    assert ch == ["Map: [[Map - Engine#Section 2]] -> [[Map - Engine - Section 2]]",
                  "Map: [[Map - Engine#section 3|three]] -> [[Map - Engine - Section 3|three]]"]
    text = (tmp_path / "Map.md").read_text()
    assert "[[Map - Engine#Nope]]" in text and "[[T-1]]" in text and "[[Map - Engine]]" in text
    assert brain_rules.broken_links(tmp_path) == []
    assert brainsplit.fix_section_links(tmp_path) == []


def test_fix_section_links_nested(tmp_path):
    for nm, x in brainsplit.split_note("Map - Engine.md", _engine(sub=1), 60, DAY).items():
        (tmp_path / nm).write_text(x)
    (tmp_path / "Map.md").write_text(FRONT + "# Map\n[[Map - Engine#Deep two]]\n")
    assert brainsplit.fix_section_links(tmp_path) == [
        "Map: [[Map - Engine#Deep two]] -> [[Map - Engine - Section 1 - Deep two]]"]
