"""Compact stage summary (ctx/stages.md) and code skeleton (ctx/skeleton.md): plain text, capped, no AI."""

from koi import prompts, stagectx


def _h(tmp_path, name, text):
    p = tmp_path / name
    p.write_text(text)
    return p


def test_stage_summary_trims_and_caps(tmp_path):
    big = "# T-1 · planner\n## Done\n" + "\n".join(f"- did {i}" for i in range(30)) + \
        "\n## Decisions and why\n- chose X\n## Files that matter\n- a.py\n"
    hs = [_h(tmp_path, f"{i:02d}-programmer.md", big) for i in range(1, 8)]
    text = stagectx.stage_summary(hs)
    assert len(text.splitlines()) <= 40
    assert "did 0" in text and "did 9" not in text and "a.py" not in text
    assert "07-programmer" in text  # newest kept when over the cap


def test_stage_summary_missing_and_questions(tmp_path):
    assert stagectx.stage_summary([]) == ""
    assert stagectx.stage_summary([tmp_path / "gone.md"]) == ""
    h = _h(tmp_path, "01-planner.md", "no sections here\n## Questions for a human\n- why?\n")
    assert "asked a human" in stagectx.stage_summary([h])
    h = _h(tmp_path, "02-planner.md", "## Questions for a human (if any)\n- why?\n")
    assert "asked a human" in stagectx.stage_summary([h])
    for none in ("- None.", "- n/a", "-", ""):
        h = _h(tmp_path, "03-planner.md", f"## Questions for a human (if any)\n{none}\n")
        assert "handed off" in stagectx.stage_summary([h])


def test_skeleton_python_and_generic(tmp_path):
    (tmp_path / "a.py").write_text("import os\n\nclass A:\n    def m(self):\n        return 1\n\ndef f():\n    pass\n")
    (tmp_path / "b.js").write_text("export function g() {}\n  function inner() {}\nconst k = 1\n")
    (tmp_path / "bin.dat").write_bytes(b"\xff\xfe\x00")
    out = stagectx.skeleton(tmp_path, ["a.py", "b.js", "bin.dat", "missing.py", "../x"])
    assert "3: class A" in out and "4:   .m" in out and "7: def f" in out
    assert "1: export function g" in out and "inner" not in out and "3: const k" in out
    assert "return 1" not in out and "missing" not in out


def test_skeleton_cap_and_empty(tmp_path):
    (tmp_path / "big.py").write_text("\n".join(f"def f{i}(): pass" for i in range(400)))
    (tmp_path / "other.py").write_text("def z(): pass\n")
    out = stagectx.skeleton(tmp_path, ["big.py", "other.py"])
    assert len(out.splitlines()) <= 150
    assert stagectx.skeleton(tmp_path, []) == ""
    assert stagectx.skeleton(tmp_path, ["nope.py"]) == ""


def test_prompt_mentions_files_only_when_present():
    base = prompts.user_prompt("programmer", "T-1", "/r", [], False, None, False)
    assert "stages.md" not in base and "skeleton.md" not in base
    full = prompts.user_prompt("programmer", "T-1", "/r", [], False, None, False,
                               has_stages=True, has_code_skeleton=True)
    assert "/r/ctx/stages.md" in full and "/r/ctx/skeleton.md" in full


def test_engine_writes_stage_context(tmp_path):
    from types import SimpleNamespace
    from koi.engine import Engine
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "m.py").write_text("def a(): pass\n")
    h = _h(tmp_path, "01-planner.md", "## Done\n- planned\n")
    events = []
    fake = SimpleNamespace(board=SimpleNamespace(handoffs=lambda tid: [h]),
                           store=SimpleNamespace(event=lambda *a, **k: events.append(a)))
    ctx = tmp_path / "ctx"
    ctx.mkdir()
    t = SimpleNamespace(id="T-1", meta={"touches": ["m.py", "gone.py"]})
    assert Engine._write_stage_context(fake, t, ctx, repo, "origin/main", "claude") == (True, True)
    assert "planned" in (ctx / "stages.md").read_text() and "def a" in (ctx / "skeleton.md").read_text()
    assert Engine._write_stage_context(fake, t, tmp_path / "nodir", repo, "origin/main", "claude") == (False, False)
    assert events  # failure logged, not raised
    assert Engine._write_stage_context(fake, t, ctx, repo, "x", "command") == (False, False)
