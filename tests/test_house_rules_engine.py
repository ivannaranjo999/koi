"""House rules in runs (T-471): the context file and prompt of every AI run, and the reviewer's bounce."""
import pytest

from koi import house_rules, paths, prompts

from conftest import write_result
from engine_helpers import happy_agent, make_engine, run_until_quiet

LINE = "- House rules of this project (every change must follow them): "


def _spy(seen, review=None):
    def script(role, spec):
        ctx = spec.workdir / "ctx"
        f = ctx / "house-rules.md"
        seen.append((role, f.read_text() if f.exists() else None, LINE in (ctx / "prompt.md").read_text()))
        if role == "reviewer" and review:
            write_result(spec, {"status": "success", "summary": "r", **review.pop(0)})
        else:
            happy_agent(role, spec)
    return script


def test_every_run_gets_the_rules_and_an_edit_reaches_the_next_run(cfg):
    house_rules.add(cfg, "one-text", "Old text.")
    seen = []
    spy = _spy(seen)

    def script(role, spec):
        spy(role, spec)
        if role == "builder":
            house_rules.edit(cfg, "one-text", "New text.")

    e = make_engine(cfg, script)
    e.board.create("Job")
    run_until_quiet(e)
    assert [r for r, _, _ in seen] == ["builder", "reviewer"]
    assert all(named for _, _, named in seen)
    assert ["Old" in text for _, text, _ in seen] == [True, False]
    assert "- one-text: New text.\n" in seen[-1][1]


def test_without_rules_nothing_is_added(cfg):
    seen = []
    e = make_engine(cfg, _spy(seen))
    e.board.create("Job")
    run_until_quiet(e)
    assert len(seen) == 2 and all(text is None and not named for _, text, named in seen)


def test_a_bad_file_is_an_event_and_never_stops_a_run(cfg):
    paths.house_rules(cfg.name).parent.mkdir(parents=True, exist_ok=True)
    paths.house_rules(cfg.name).write_text("- Bad: x\n")
    seen = []
    e = make_engine(cfg, _spy(seen))
    t = e.board.create("Job")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "ready_to_merge"
    assert all(text is None for _, text, _ in seen)
    assert any(ev["kind"] == "house_rules_error" and "line 1 skipped" in ev["message"] for ev in e.store.events(200))


@pytest.mark.parametrize("names,kind,log,docs", [
    (["one-text", "nope"], "docs", "reviewer requested changes (house rule: one-text), ", 0),
    (["nope"], "docs", "reviewer requested changes (docs only)", 1),
])
def test_a_violation_bounces_with_the_name_as_a_code_problem(cfg, names, kind, log, docs):
    house_rules.add(cfg, "one-text", "Text.")
    review = [{"verdict": "changes_requested", "blocking_kind": kind, "house_rules": names}, {"verdict": "approve"}]
    e = make_engine(cfg, _spy([], review))
    t = e.board.create("Job")
    run_until_quiet(e)
    t = e.board.get(t.id)
    assert t.status == "ready_to_merge" and t.meta["bounces"] == 1
    assert log in t.text() and "nope" not in t.text()
    assert int(t.meta.get("docs_bounces") or 0) == docs


def test_an_approval_that_lists_a_violation_stays_an_approval(cfg):
    house_rules.add(cfg, "one-text", "Text.")
    e = make_engine(cfg, _spy([], [{"verdict": "approve", "house_rules": ["one-text"]}]))
    t = e.board.create("Job")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "ready_to_merge" and not e.board.get(t.id).meta.get("bounces")


def test_prompts_differ_only_by_the_line():
    args = ("reviewer", "T-001", "/work", [], True, "b", True)
    plain, ruled = prompts.user_prompt(*args), prompts.user_prompt(*args, house_rules=True)
    assert ruled.replace(f"{LINE}/work/ctx/house-rules.md\n", "") == plain != ruled
    args = ("T-001", "/work", ["a.py"], None)
    plain, ruled = prompts.resolver_prompt(*args), prompts.resolver_prompt(*args, house_rules=True)
    assert ruled.replace(f"{LINE}/work/ctx/house-rules.md\n", "") == plain != ruled


@pytest.mark.parametrize("role", ["_common", "reviewer", "diffreview", "resolver"])
def test_role_files_name_the_rules(role):
    assert "ctx/house-rules.md" in prompts.builtin_text(role)


@pytest.mark.parametrize("role", ["builder", "uiux"])
def test_who_builds_checks_the_rules_against_the_own_diff(role):
    assert "go through its rules one by one against your diff" in prompts.builtin_text(role)


@pytest.mark.parametrize("role", ["reviewer", "diffreview"])
def test_a_review_names_the_kind_of_each_finding(role):
    assert "`finding_kinds`" in prompts.builtin_text(role) or '`"finding_kinds"`' in prompts.builtin_text(role)
