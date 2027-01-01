from pathlib import Path

import pytest

from conftest import git, write_result
from engine_helpers import happy_agent, make_engine, run_until_quiet
from koi import codesize
from koi.config import CodeConfig
from workflows import planner_roles


def _commit(repo, name, text, msg="c"):
    p = repo / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    git("add", ".", cwd=repo)
    git("commit", "-q", "-m", msg, cwd=repo)


def lines(n):
    return "x\n" * n


def test_limit_for():
    c = CodeConfig()
    assert codesize.limit_for("src/a.py", c) == 400
    assert codesize.limit_for("tests/test_a.py", c) == 800
    assert codesize.limit_for("test_a.py", c) == 800
    assert codesize.limit_for("web/a.spec.ts", c) == 800
    assert codesize.limit_for("README.md", c) == 0
    assert codesize.limit_for("a/vendor/x.py", c) == 0
    assert codesize.limit_for("package-lock.json", c) == 0
    c.max_file_lines = 300
    assert codesize.limit_for("src/a.py", c) == 300
    assert codesize.limit_for("tests/test_a.py", c) == 600
    assert codesize.limit_for("tests/vendor/x.py", c) == 0  # size_exclude still wins
    c.max_file_lines = 0
    assert codesize.limit_for("src/a.py", c) == 0
    assert codesize.limit_for("tests/test_a.py", c) == 0


def test_count_lines():
    assert codesize.count_lines("a\nb\n") == 2
    assert codesize.count_lines(b"a\0b\n") == 0
    assert codesize.count_lines(None) == 0


def test_growth(repo):
    c = CodeConfig(max_file_lines=10)
    _commit(repo, "over.py", lines(12))
    _commit(repo, "under.py", lines(5))
    _commit(repo, "gone.py", lines(20))
    _commit(repo, "same.py", lines(20))
    _commit(repo, "shrink.py", lines(30))
    git("checkout", "-q", "-b", "t", cwd=repo)
    _commit(repo, "over.py", lines(15))  # grew while over
    _commit(repo, "under.py", lines(11))  # crossed
    _commit(repo, "new.py", lines(50))  # new file
    _commit(repo, "doc.md", lines(50))  # excluded
    _commit(repo, "shrink.py", lines(20))
    git("rm", "-q", "gone.py", cwd=repo)
    git("commit", "-q", "-m", "rm", cwd=repo)
    found = {f.path: f for f in codesize.growth(repo, "main", "refs/heads/t", c)}
    assert set(found) == {"over.py", "under.py", "new.py"}
    assert not found["over.py"].crossed and found["under.py"].crossed and found["new.py"].old == 0
    assert codesize.growth(repo, "main", "refs/heads/t", CodeConfig(max_file_lines=0)) == []


def test_growth_counts_moved_in_file_that_grew(repo):
    c = CodeConfig(max_file_lines=10)
    _commit(repo, "old/a.py", lines(8))
    git("checkout", "-q", "-b", "t", cwd=repo)
    git("mv", "old/a.py", "new_a.py", cwd=repo)
    (repo / "new_a.py").write_text(lines(9) + "y\n" * 3)
    git("add", ".", cwd=repo)
    git("commit", "-q", "-m", "mv", cwd=repo)
    found = codesize.growth(repo, "main", "refs/heads/t", c)
    assert [(f.path, f.old, f.new) for f in found] == [("new_a.py", 0, 12)]


def test_note_and_hotfix():
    f = [codesize.Finding("a.py", 300, 450, 400, True), codesize.Finding("b.py", 500, 520, 400, False)]
    text = codesize.note(f, False, "T-1")
    assert "# T-1 · coordinator" in text and "a.py: 300 → 450 lines, limit 400, crossed" in text
    assert "grew while over" in text and "hotfix" not in text
    assert "hotfix: informational only, do not request changes for size" in codesize.note(f, True)


def test_doctor_check(cfg):
    assert codesize.doctor_check(cfg) == []
    _commit(cfg.repo, "big.py", lines(500))
    (c,) = codesize.doctor_check(cfg)
    assert c.name == "code size" and not c.ok and not c.required and "big.py (500)" in c.detail
    cfg.code.max_file_lines = 0
    assert codesize.doctor_check(cfg) == []


def _big_engine(cfg, seen):
    cfg.proof.mode = "off"  # this agent leaves no proof; the gate has its own tests
    def agent(role, spec, verdicts=None):
        seen.append(role)
        if role in ("programmer", "builder"):
            _commit(spec.workdir / "repo", "big.py", lines(500), f"{spec.ticket_id}: big")
            write_result(spec, {"status": "success", "summary": "built"})
        else:
            happy_agent(role, spec, verdicts)
    return make_engine(cfg, agent)


def _notes(e, tid):
    return list((e.board.handoffs_dir / tid).glob("*-coordinator.md"))


def test_engine_adds_size_note(cfg):
    seen = []
    e = _big_engine(cfg, seen)
    t = e.board.create("Job")
    e.board.update(t.id, status="planned", role="programmer")
    run_until_quiet(e)
    notes = _notes(e, t.id)
    assert notes and "big.py" in notes[0].read_text()
    assert any(d["kind"] == "size" for d in e.store.decisions(t.id))
    assert "reviewer" in seen
    assert e.board.get(t.id).status != "failed"


def test_engine_hotfix_note_is_informational(cfg):
    e = _big_engine(cfg, [])
    t = e.board.create("Job", hotfix=True)
    e.board.update(t.id, status="planned", role="programmer")
    run_until_quiet(e)
    notes = _notes(e, t.id)
    assert notes and "informational" in notes[0].read_text().lower()
    assert e.board.get(t.id).status != "failed"


def test_engine_small_ticket_gets_the_size_note(cfg):
    cfg.workflow = planner_roles()
    seen = []
    e = _big_engine(cfg, seen)
    t = e.board.create("Job", complexity="small")
    e.board.update(t.id, status="planned", role="programmer")
    run_until_quiet(e)
    assert any(d["kind"] == "size" for d in e.store.decisions(t.id))
    assert _notes(e, t.id)


def test_engine_size_check_error_never_blocks(cfg, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(codesize, "growth", boom)
    e = _big_engine(cfg, [])
    t = e.board.create("Job")
    e.board.update(t.id, status="planned", role="programmer")
    run_until_quiet(e)
    assert e.board.get(t.id).status != "failed"
    assert any(ev["kind"] == "size_check_error" for ev in e.store.events_of_kind("size_check_error"))


def test_vendored_and_generated_files_have_no_limit(tmp_path):
    """T-395: files marked linguist-vendored or linguist-generated in .gitattributes are not the project's code."""
    import subprocess
    from types import SimpleNamespace

    from koi import codesize
    r = tmp_path / "r"
    r.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=r, check=True)
    (r / "lib").mkdir()
    (r / "lib" / "big.py").write_text("x = 1\n" * 50)
    (r / "gen.py").write_text("x = 1\n" * 50)
    (r / "own.py").write_text("x = 1\n" * 50)
    (r / ".gitattributes").write_text("lib/** linguist-vendored\ngen.py linguist-generated=true\n")
    subprocess.run(["git", "add", "."], cwd=r, check=True)
    code = SimpleNamespace(max_file_lines=10, size_exclude=[])
    assert [p for p, _, _ in codesize.over_limit(r, code)] == ["own.py"]
    assert codesize.vendored(r, ["lib/big.py", "gen.py", "own.py"]) == {"lib/big.py", "gen.py"}


def test_only_new_files_count_in_a_project_with_small_changes(repo):
    c = CodeConfig()
    _commit(repo, "old.py", lines(5000))
    _commit(repo, "moved.py", "".join(f"y{i} = {i}\n" for i in range(900)))
    git("checkout", "-q", "-b", "t", cwd=repo)
    _commit(repo, "old.py", lines(5100))
    git("mv", "moved.py", "there.py", cwd=repo)
    _commit(repo, "new.py", "".join(f"z{i} = {i}\n" for i in range(450)))
    assert [f.path for f in codesize.growth(repo, "main", "refs/heads/t", c, True)] == ["new.py"]
    assert {f.path for f in codesize.growth(repo, "main", "refs/heads/t", c)} == {"new.py", "old.py", "there.py"}


@pytest.mark.parametrize("small", [True, False])
def test_engine_growing_an_old_file(cfg, small):
    _commit(cfg.repo, "big.py", "".join(f"y{i} = {i}\n" for i in range(5000)))
    cfg.code.small_changes = small
    cfg.proof.mode = "off"

    def agent(role, spec):
        if role != "builder":
            return happy_agent(role, spec)
        repo = spec.workdir / "repo"
        _commit(repo, "feature.py", "x = 1\n")
        _commit(repo, "big.py", (repo / "big.py").read_text() + "more = 1\n")
        write_result(spec, {"status": "success", "summary": "built"})

    e = make_engine(cfg, agent)
    t = e.board.create("Job")
    e.board.update(t.id, status="planned", role="programmer")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "ready_to_merge"
    assert any(d["kind"] == "size" for d in e.store.decisions(t.id)) is not small
