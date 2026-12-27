"""The pure part of the weekly architecture review: when, why not, the stage, the one cleanup ticket (T-474)."""

import datetime as dt
from pathlib import Path

import pytest

from koi import arch_review
from koi.board import Ticket
from koi.engine_parts.common import role_for
from koi.plan_queue import plan_queue
from koi.workflow import Stage, Workflow, parse_workflow, preset
from workflows import old_roles, short

NOW = dt.datetime(2026, 12, 24, 12, 0, tzinfo=dt.timezone.utc)
DAY = dt.timedelta(days=1)


def ticket(tid="T-1", status="backlog", **meta):
    return Ticket(Path(f"{tid}-x.md"), {"id": tid, "title": "x", "status": status, **meta}, "")


def review(tid="T-1", status="backlog", **meta):
    return ticket(tid, status, review="architecture", **meta)


def files(tmp_path, *texts):
    out = []
    for i, text in enumerate(texts, 1):
        out.append(tmp_path / f"{i:02d}-x.md")
        out[-1].write_text(text)
    return out


def test_due_a_week_after_the_last_run_or_after_the_start():
    assert not arch_review.due(None, NOW - 6 * DAY, NOW)
    assert arch_review.due(None, NOW - 7 * DAY, NOW)
    assert not arch_review.due(NOW - 6 * DAY, NOW - 90 * DAY, NOW)
    assert arch_review.due(NOW - 7 * DAY, NOW - 90 * DAY, NOW)


@pytest.mark.parametrize("tickets,changed,why", [
    ([], True, None),
    ([], False, "no code file changed"),
    ([review()], True, "T-1"),
    ([review(status="needs_human")], True, "T-1"),
    ([review(status="split"), ticket("T-2", "planned", parent="T-1")], True, "T-2"),
    ([review(status="split"), ticket("T-2", "split", parent="T-1"), ticket("T-3", "review", parent="T-2")], True, "T-3"),
    ([review(status="split"), ticket("T-2", "done", parent="T-1")], True, None),
    ([review(status="split"), ticket("T-2", "dropped", parent="T-1")], True, None),
    ([ticket("T-9")], True, None),  # other open tickets do not matter
])
def test_skip_reason(tickets, changed, why):
    got = arch_review.skip_reason(tickets, changed)
    assert got is None if why is None else why in got


@pytest.mark.parametrize("wf", [preset("default"), preset("design"), old_roles(), parse_workflow(short())],
                         ids=["default", "design", "old roles", "short"])
def test_the_architect_runs_the_review_in_the_first_stage_only(wf):
    assert role_for(review(), wf) == "architect"
    assert role_for(ticket(), wf) != "architect"
    assert role_for(review(status="in_progress"), wf) != "architect"


def test_the_first_stages_own_settings_do_not_reach_the_architect():
    wf = Workflow([Stage("ask", kind="human", on_pass="make"),
                   Stage("make", roles=["builder"], model="small", tools=["Bash"], max_turns=5, skills=["x"], mcp=["y"],
                         tool="codex"), Stage("done", kind="automatic")])
    assert arch_review.first_stage(wf).id == "make"  # not the stage that waits for a person
    st = arch_review.stage_for(review(status="make"), wf)
    assert (st.roles, st.model, st.tools, st.max_turns, st.skills, st.mcp, st.tool) == \
        (["architect"], "auto", None, None, None, [], "codex")
    wf.stages[1].tool = "command"
    assert arch_review.stage_for(review(status="make"), wf).tool is None


def test_a_review_neither_waits_for_nor_uses_up_the_planning_queue():
    wf = old_roles()
    idea, planned = ticket("T-2", priority=3), ticket("T-3", "planned")
    allowed, waiting = plan_queue([review(), idea], {"T-1"}, 1, wf)
    assert [t.id for t in allowed] == ["T-2"] and not waiting
    assert "T-1" not in [t.id for t in plan_queue([review(), planned], set(), 1, wf)[1]]


def test_cleanup_none_without_a_ticket(tmp_path):
    assert arch_review.cleanup([]) is None
    assert arch_review.cleanup(files(tmp_path, "\n")) is None


def test_cleanup_is_a_chore_with_priority_3(tmp_path):
    meta, body, extra = arch_review.cleanup(files(
        tmp_path, "---\ntitle: One formatter\nkind: feature\npriority: 1\npriority_reason: urgent\nhotfix: true\n"
        "depends_on: [02]\ntouches: a.py\n---\n## Goal\nx\n"))
    assert meta == {"title": "One formatter", "kind": "chore", "priority": 3, "touches": ["a.py"]}
    assert "## Goal" in body and extra == 0


@pytest.mark.parametrize("head,want", [
    ("kind: bug\npriority_reason: users see two times", ("bug", 2)), ("kind: bug", ("chore", 3))])
def test_cleanup_is_a_bug_only_with_a_reason(tmp_path, head, want):
    meta, body, _ = arch_review.cleanup(files(tmp_path, f"---\ntitle: t\n{head}\n---\nx\n"))
    assert (meta["kind"], meta["priority"]) == want
    assert ("users see two times" in body) == (want[0] == "bug")


def test_more_files_become_further_findings_of_the_first(tmp_path):
    meta, body, extra = arch_review.cleanup(files(
        tmp_path, "---\ntitle: A\ntouches: [a.py, b.py]\n---\n## Goal\nfirst\n",
        "---\ntitle: B\ntouches: [b.py, c.py]\n---\n## Goal\nsecond\n", "no front matter\n"))
    assert meta["title"] == "A" and meta["touches"] == ["a.py", "b.py", "c.py"] and extra == 2
    assert body.count("## Further findings") == 1
    assert "### B\n\n#### Goal\nsecond" in body and "### More\n\nno front matter" in body
