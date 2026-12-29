"""After an OK koi asks again only when something the person can see may have changed (T-578)."""

import pytest

from koi import gates, gitcore, gitmerge
from koi.commands import gate_todo
from koi.views import ticket as ticket_view
from koi.workflow import preset

from conftest import git, write_result
from engine_helpers import make_engine, run_until_quiet

CODERS = ("builder", "uiux")


@pytest.fixture
def approved(cfg):
    """`approved(files, when)`: the first run builds `page.css`, the person says OK, the ticket goes back to the
    agent, whose next runs write `files`. Returns (engine, ticket id) before that run."""
    def start(files, when="design", say_ok=True):
        cfg.workflow = preset("design")
        cfg.workflow.get("approve").when = when
        cfg.git.auto_merge = True
        plan = [{"page.css": "a {}\n"}, *files]

        def agent(role, spec):
            if role not in CODERS:
                write_result(spec, {"status": "success", "verdict": "approve", "summary": "fine"})
                return
            repo = spec.workdir / "repo"
            for name, text in (plan.pop(0) if plan else {}).items():
                (repo / name).parent.mkdir(parents=True, exist_ok=True)
                (repo / name).write_text(text)
            git("add", ".", cwd=repo)
            git("commit", "-q", "--allow-empty", "-m", f"{spec.ticket_id}: work", cwd=repo)
            shot = spec.workdir / "out" / "shots" / "a.png"
            shot.parent.mkdir(parents=True, exist_ok=True)
            shot.write_bytes(b"proof")
            write_result(spec, {"status": "success", "summary": "built"})

        e = make_engine(cfg, agent)
        e.asked = []
        e.notify = lambda msg, tid=None, kind="notice": (
            e.asked.append((msg,)) if "waits for your OK" in msg else None)
        t = e.board.create("Card", status="planned", role="uiux" if when == "design" else "programmer")
        run_until_quiet(e, 8)
        assert e.board.get(t.id).meta["gate"]["head"] and len(e.asked) == 1
        if say_ok:
            gates.approve(e.board, t.id)
            e.board.update(t.id, status="in_progress")  # e.g. a failed check on the merged code
        return e, t.id
    return start


def coding_runs(e):
    return [r for r, _ in e.runner.started if r in CODERS]


def assert_kept(e, tid, reason):
    t = e.board.get(tid)
    assert t.status == "done" and t.meta["merged"] and len(e.asked) == 1 and len(coding_runs(e)) == 2
    assert t.meta["gate"]["id"] == "G1" and f"your OK (G1) still holds: {reason}" in t.body
    said = " ".join(ticket_view.render(e.cfg, e.board, e.store, tid).split())
    assert "your OK (G1) still holds" in said


def assert_asked(e, tid, line):
    t = e.board.get(tid)
    assert t.status == "approve" and (t.meta["gate"]["id"], t.meta["gate"]["state"]) == ("G2", "open")
    assert len(e.asked) == 2 and all(line in text for text in e.asked[1]) and line in t.body
    asked = next(d for d in e.store.decisions(tid, 20) if d["choice"] == "asked")
    assert line in asked["reason"] and f"Why again:   {line}" in gate_todo.details(e.cfg, t, t.meta["gate"])


@pytest.mark.parametrize("when", ["design", "all"])
@pytest.mark.parametrize("files, reason", [
    ({"tests/test_page.py": "x = 1\n"}, "only tests changed (tests/test_page.py)"),
    ({"docs/page.md": "x\n", "CHANGELOG.md": "- x\n"}, "only docs changed (CHANGELOG.md, docs/page.md)"),
])
def test_tests_and_docs_keep_the_ok(approved, when, files, reason):
    e, tid = approved([files], when)
    run_until_quiet(e, 8)
    assert_kept(e, tid, reason)


@pytest.mark.parametrize("files, line", [
    ({"page.css": "b {}\n", "tests/test_page.py": "x = 1\n"}, "Changed since your last OK (G1): page.css"),
    ({"app.py": "x = 1\n"}, "Changed since your last OK (G1): app.py"),
])
def test_ui_and_other_code_ask_again(approved, files, line):
    e, tid = approved([files])
    run_until_quiet(e, 8)
    assert_asked(e, tid, line)


def test_work_from_the_work_branch_keeps_the_ok(approved, cfg):
    e, tid = approved([{}])
    branch, repo = e.board.get(tid).meta["branch"], cfg.repo
    before = git("rev-parse", "HEAD", cwd=repo).strip()
    (repo / "other.css").write_text("c {}\n")
    git("add", ".", cwd=repo)
    git("commit", "-q", "-m", "other ticket", cwd=repo)
    work = git("rev-parse", "--abbrev-ref", "HEAD", cwd=repo).strip()
    git("checkout", "-q", branch, cwd=repo)
    git("merge", "-q", "--no-edit", work, cwd=repo)
    git("checkout", "-q", work, cwd=repo)
    assert git("diff", "--name-only", before, branch, cwd=repo).split() == ["other.css", "page.css"]
    run_until_quiet(e, 8)
    assert_kept(e, tid, "nothing of the ticket's own work changed")


def test_a_failed_comparison_asks_again(approved, monkeypatch):
    def broken(*a):
        raise gitcore.GitError("no such commit")

    monkeypatch.setattr(gitmerge, "changed_since", broken)
    e, tid = approved([{"tests/test_page.py": "x = 1\n"}])
    run_until_quiet(e, 8)
    assert_asked(e, tid, "koi could not compare the work with your last OK (G1)")
    assert [x for x in e.store.events(limit=500) if x["kind"] == "approval_compare"]


def test_an_ok_from_before_the_update_asks_again(approved):
    e, tid = approved([{"tests/test_page.py": "x = 1\n"}])
    old = {k: v for k, v in e.board.get(tid).meta["gate"].items() if k not in ("head", "ok", "changed")}
    e.board.update(tid, gate=old)
    run_until_quiet(e, 8)
    assert_asked(e, tid, "koi could not compare")


def test_a_wish_always_leads_to_a_new_question(approved):
    tests = [{"tests/test_page.py": f"x = {i}\n"} for i in range(3)]
    e, tid = approved(tests, say_ok=False)
    gates.answer(e.board, tid, "make the title smaller")
    run_until_quiet(e, 8)
    t = e.board.get(tid)  # only tests changed, but the person asked for something
    assert t.status == "approve" and t.meta["gate"]["id"] == "G2" and t.meta["gate"]["changed"] == ""
    e, tid = approved([{"page.css": "b {}\n"}, *tests])
    run_until_quiet(e, 8)
    gates.answer(e.board, tid, "make the title smaller", "G2")  # the OK of G1 must not cover this either
    run_until_quiet(e, 8)
    gate = e.board.get(tid).meta["gate"]
    assert (gate["id"], gate["state"], gate["ok"]["id"]) == ("G3", "open", "G1") and "page.css" in gate["changed"]


def test_later_work_is_compared_with_what_the_person_saw(approved):
    e, tid = approved([{"tests/test_page.py": "x = 1\n"}, {"app.py": "x = 1\n"}])
    e.cfg.git.auto_merge = False
    run_until_quiet(e, 8)
    assert e.board.get(tid).status == "ready_to_merge" and len(e.asked) == 1
    e.board.update(tid, status="in_progress")
    run_until_quiet(e, 8)
    assert_asked(e, tid, "Changed since your last OK (G1): app.py")
