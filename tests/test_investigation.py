from koi import investigation as inv


def test_read(tmp_path):
    assert inv.read(tmp_path) is None
    (tmp_path / "investigation.md").write_text("  \n")
    assert inv.read(tmp_path) is None
    (tmp_path / "investigation.md").write_text("x" * 9000)
    got = inv.read(tmp_path)
    assert got.endswith("(cut)") and len(got) < 8100
    (tmp_path / "investigation.md").write_text(" found it \n")
    assert inv.read(tmp_path) == "found it"


def test_with_section_positions_and_replace():
    assert inv.with_section("## Goal\nx\n", "why").endswith("## Investigation\nwhy\n")
    body = "## Goal\nx\n\n## Log\n- a\n"
    out = inv.with_section(body, "first")
    assert out.index("## Investigation") < out.index("## Log") and "- a" in out
    out2 = inv.with_section(out, "second")
    assert out2.count("## Investigation") == 1 and "first" not in out2 and "second" in out2
    assert "## Goal" in out2 and out2.rstrip().endswith("- a")


def test_with_section_demotes_headings():
    out = inv.with_section("## Log\n- a\n", "## Root cause\nbad\n### Sub")
    assert "### Root cause" in out and "\n## Root cause" not in out and "### Sub" in out


def test_normalize_resolution():
    assert inv.normalize_resolution("Not-a-bug") == "not_a_bug"
    assert inv.normalize_resolution("bogus") is None and inv.normalize_resolution(None) is None
