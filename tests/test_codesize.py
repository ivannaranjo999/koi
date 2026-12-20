from pathlib import Path

from conftest import git
from engine_helpers import happy_agent, make_engine, run_until_quiet
from koi import codesize
from koi.config import CodeConfig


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
    c.max_test_file_lines = 0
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


def test_engine_adds_size_note(cfg):
    def agent(role, spec, verdicts=None):
        if role == "programmer":
            _commit(spec.workdir / "repo", "big.py", lines(500), f"{spec.ticket_id}: big")
            from conftest import write_result
            write_result(spec, {"status": "success", "summary": "built"})
        else:
            happy_agent(role, spec, verdicts)
    e = make_engine(cfg, agent)
    t = e.board.create("Job")
    e.board.update(t.id, status="planned", role="programmer")
    run_until_quiet(e)
    notes = list((e.board.handoffs_dir / t.id).glob("*-coordinator.md"))
    assert notes and "big.py" in notes[0].read_text()
    assert any(d["kind"] == "size" for d in e.store.decisions(t.id))
    assert e.board.get(t.id).status != "failed"
