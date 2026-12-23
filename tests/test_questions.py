import pytest

from koi import answers, config, projects, questions as q, settings
from koi.board import Board

NOW = "2026-12-23 10:00"


class T:
    def __init__(self, qs):
        self.meta = {"questions": qs}


def test_normalize_dicts_strings_and_limit():
    qs = q.normalize([{"question": "Dark\nmode?", "default": "Yes"}, "Which port?", {"text": " "}, 7,
                      {"text": "Name?", "default": "koi", "kind": "nope"}, "fourth"], now=NOW)
    assert [(x["id"], x["text"], x["default"], x["kind"], x["yes_no"]) for x in qs] == [
        ("Q1", "Dark mode?", "Yes", "go", True), ("Q2", "Which port?", "", "wait", False),
        ("Q3", "Name?", "koi", "go", False)]
    assert qs[0]["status"] == "open" and qs[0]["asked"] == NOW and qs[0]["role"] == "planner"
    assert q.normalize([{"text": "Ok?", "default": False, "yes_no": False}])[0]["default"] == "no"
    assert q.normalize([{"text": "Ok?", "yes_no": True}])[0]["yes_no"] is True


@pytest.mark.parametrize("mode,kinds", [("auto", ["go", "wait"]), ("never_wait", ["go", "go"]),
                                        ("always_wait", ["wait", "wait"])])
def test_normalize_mode(mode, kinds):
    assert [x["kind"] for x in q.normalize([{"text": "a", "kind": "go"}, "b"], mode)] == kinds


@pytest.mark.parametrize("raw", [None, 3, {}, [None, {"text": 5}]])
def test_normalize_never_raises(raw):
    assert q.normalize(raw) == []
    assert q.normalize_interview(raw) == []


def test_answer_defaults_and_late_answers():
    qs = q.normalize([{"text": "a", "default": "Yes"}, {"text": "b", "default": "x"},
                      {"text": "c", "default": "d", "kind": "wait"}], now=NOW)
    one = q.answer(qs, "q1", "  yes ", now=NOW)
    assert one[0]["status"] == "answered" and one[0]["differs"] is False and qs[0]["status"] == "open"
    two = q.answer(one, "Q2", "other", now=NOW)
    assert two[1]["differs"] and two[1]["answered_at"] == NOW
    assert [x["id"] for x in q.late_answers(T(two))] == ["Q2"]
    assert q.answer(qs, "Q2", "")[1]["answer"] == "x"
    done = q.answer_defaults(two)
    assert done[1]["answer"] == "other" and done[2]["answer"] == "d" and not done[2]["differs"]
    two[1]["handled"] = True
    assert q.late_answers(T(two)) == []
    with pytest.raises(KeyError):
        q.answer(qs, "Q9")
    with pytest.raises(ValueError):
        q.answer(one, "Q1")


def test_waiting_and_broken_meta():
    old, new = q.normalize(["a"], now="2026-12-01 09:00"), q.normalize(["b"], now=NOW)
    new[0]["id"] = "Q2"
    ticket = T([*new, *old, "junk"])
    assert len(q.questions(ticket)) == len(q.open_questions(ticket)) == len(q.waiting(ticket)) == 2
    assert q.waiting_since(ticket) == "2026-12-01 09:00"
    assert q.waiting_since(T("junk")) is None


def test_markdown_bodies():
    qs = q.normalize([{"text": "a?", "default": "yes"}, "b?"])
    assert q.assumptions_md(qs, ["Linux only", ""]) == "- Q1 (assumed): a? -> yes\n- Linux only"
    assert q.assumptions_md(q.answer(qs, "Q2", "no")).endswith("- Q2 (answered): b? -> no")
    items = q.normalize_interview([{"q": "Where?", "a": "cli", "basis": "found", "evidence": "cli.py"},
                                   {"q": "Why?"}] + [{"q": "x"}] * 9)
    assert len(items) == q.MAX_INTERVIEW and items[1]["basis"] == "guess"
    assert q.interview_md(items[:2]) == "- Where? -> cli (found: cli.py)\n- Why? -> (no answer) (guess)"


def test_set_section():
    body = "## Goal\nx\n\n## Log\n- l\n"
    added = q.set_section(body, "Assumptions", "- a")
    assert added == "## Goal\nx\n\n## Assumptions\n- a\n\n## Log\n- l\n"
    assert q.set_section(added, "Assumptions", "- b") == added.replace("- a", "- b")
    assert q.set_section("## Goal\nx\n", "Decisions", "## sub") == "## Goal\nx\n\n## Decisions\n### sub\n"
    assert q.set_section("## Decisions\nold\n", "Decisions", "new") == "## Decisions\nnew\n"
    assert q.set_section(added, "Assumptions", "  ") == added


def test_answers_change_only_meta_and_log(tmp_path):
    board = Board(tmp_path)
    board.ensure()
    t = board.create("x", "## Goal\ny", status="needs_human",
                     questions=q.normalize(["a", {"text": "b", "default": "z"}]))
    assert answers.answer_question(board, t.id, "q1", "sure") == f"{t.id}: answered Q1: sure"
    after = board.get(t.id)
    assert after.status == "needs_human" and "answered Q1: sure" in after.body
    assert [x["status"] for x in q.questions(after)] == ["answered", "open"]
    assert answers.answer_all_defaults(board, t.id) == f"{t.id}: answered Q2: z"
    assert answers.answer_all_defaults(board, t.id) == f"{t.id}: no open questions"
    with pytest.raises(KeyError):
        answers.answer_question(board, t.id, "Q7")


def test_planner_questions_setting(repo):
    projects.init_project(repo, "demo")  # a project file without `planner:`, like an old one
    name = "demo"
    assert config.load(name).planner.questions == "auto"
    settings.set_value("project", name, "planner.questions", "never_wait")
    assert config.load(name).planner.questions == "never_wait"
    with pytest.raises(ValueError):
        settings.set_value("project", name, "planner.questions", "sometimes")
    with pytest.raises(ValueError):
        config._build_planner({"questions": "sometimes"})
