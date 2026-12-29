"""When to release: the pure `decide()` rules and the engine's release check (rules, model, manual mode)."""

import json

import pytest

from conftest import git
from koi import release as rel, release_decide
from koi.release_decide import Decision, ReleaseRules, ReleaseTicket as RT, decide
from test_release import _auto_setup, changelog_agent, make_engine, run_until_quiet

R5 = ReleaseRules(release_every=5)
FIX = ["- Fix a crash"]


def test_nothing_unreleased_waits():
    assert decide([], [], R5, {}) == Decision("wait", "nothing unreleased")
    assert decide([], FIX, R5, {}, commits=2).action == "unsure"  # hand commits only


def test_docs_only_waits():
    d = decide([RT("T-1")], ["- docs: explain x", "- chore: bump"], R5, {})
    assert d.action == "wait" and "docs" in d.reason
    assert decide([RT("T-1", touches=["README.md", "docs/a.md"])], FIX, R5, {}).action == "wait"
    assert decide([RT("T-1", touches=["src/a.py"])], FIX, R5, {}).action == "release"
    assert decide([RT("T-1", touches=["README.md"])], FIX, R5, {}).blocked  # max-wait clock runs
    many = [RT(f"T-{i}") for i in range(6)]
    assert decide(many, ["- docs: x"], R5, {}).action == "wait"  # docs-only beats the count


def test_n_tickets_release():
    kids = {"T-p": ["T-x"]}
    d = decide([RT(f"T-{i}", parent="T-p") for i in range(5)], FIX, R5, kids)
    assert d.action == "wait" and d.blocked  # the open-parent hold beats release_every
    assert decide([RT(f"T-{i}") for i in range(2)], FIX, R5, {}).action == "release"  # parentless: finished
    assert decide([RT(f"T-{i}", parent="T-p") for i in range(9)], FIX, ReleaseRules(0), kids).action == "wait"  # 0 = off


def test_finished_feature_triggers_release():
    assert decide([RT("T-2")], FIX, R5, {}) == Decision("release", "feature T-2 finished")
    d = decide([RT("T-2", parent="T-1")], FIX, R5, {})  # last child merged
    assert d == Decision("release", "feature T-2 finished (all its tickets are merged)")


def test_open_parent_holds_a_child_back_without_asking():
    only_child = [RT("T-2", parent="T-1")]
    d = decide(only_child, FIX, R5, {"T-1": ["T-3"]})
    assert d.action == "wait" and d.blocked and "T-1" in d.reason and "T-3" in d.reason
    assert decide([RT("T-2", parent="T-1", kind="bug")], FIX, R5, {"T-1": ["T-3"]}).action == "release"
    assert decide(only_child, FIX, R5, {"T-1": ["T-3"]}, idle=True).action == "release"
    d = decide(only_child + [RT("T-5")], FIX, R5, {"T-1": ["T-3"]})
    assert d == Decision("release", "feature T-5 finished")  # includes T-2 (release ships all unreleased)


def test_debounce_waits_then_releases():
    d = decide([RT("T-2")], FIX, R5, {}, settled=False, debounce_minutes=10)
    assert d == Decision("wait", "feature T-2 finished; releasing after the 10-minute debounce")
    assert decide([RT(f"T-{i}", parent="T-p") for i in range(5)], FIX, R5, {"T-p": ["T-x"]}, settled=False).action == "wait"
    # idle and hotfix ignore the debounce
    assert decide([RT("T-2")], FIX, R5, {}, idle=True, settled=False).action == "release"
    assert decide([RT("T-2", kind="bug")], FIX, R5, {}, settled=False) == Decision("release", "hotfix: T-2 is a bug fix")


def test_only_waiting_for_tokens_is_idle():
    kids = {"T-1": ["T-3"]}
    d = decide([RT("T-2", parent="T-1")], ["- docs: x"], R5, kids, settled=False, only_tokens=True)
    assert d == Decision("release", "idle: every open ticket only waits for usage")
    assert decide([RT("T-2", ships_pending=["T-3"])], FIX, R5, kids, only_tokens=True).action == "wait"
    assert decide([], [], R5, {}, only_tokens=True).action == "wait"


def test_incomplete_ships_with_group_waits():
    d = decide([RT("T-2", ships_pending=["T-3"])], FIX, R5, {})
    assert d.action == "wait" and "T-3" in d.reason


def test_ambiguous_is_unsure():
    assert decide([], FIX, R5, {}, commits=2).action == "unsure"


def test_prompt_has_only_the_given_unreleased_lines():
    text = "# Changelog\n\n## Unreleased\n\n- Fix a crash\n\n## v0.0.1\n\n- Old human actions feature\n"
    p = release_decide.release_prompt(["T-1 Fix"], rel.unreleased_lines(text))
    assert "Fix a crash" in p and "Old human actions" not in p and "ignore anything else" in p


def test_parse_answer():
    assert release_decide.parse_answer("YES: complete set") == (True, "complete set")
    assert release_decide.parse_answer("no - too small\nmore") == (False, "too small")
    assert release_decide.parse_answer("maybe") is None and release_decide.parse_answer(None) is None


def _checks(e):
    return [ev["message"] for ev in e.store.events(200) if ev["kind"] == "release_check"]


@pytest.fixture
def unsure(monkeypatch):
    """Make the parent-hold rule unsure, so the model path of the engine can be tested."""
    real = release_decide.decide

    def fake(*a, **k):
        d = real(*a, **k)
        return Decision("unsure", d.reason) if d.action == "wait" and "belongs to" in d.reason else d

    monkeypatch.setattr(release_decide, "decide", fake)


def _with_lines(e):
    """The fake agent leaves no changelog line on dev; give the release check one."""
    real = e._release_inputs
    e._release_inputs = lambda: (lambda r: (r[0], ["- Fix a crash"], *r[2:]))(real())


def _merged_engine(cfg, tmp_path, mode="manual", busy=True):
    remote = _auto_setup(cfg, tmp_path)
    cfg.git.release = mode
    e = make_engine(cfg, changelog_agent)
    parent = None
    if busy:  # a fresh needs_human ticket: not idle, so the normal rules apply
        parent = e.board.create("Waiting for you", status="needs_human").id
        e.board.create("Sibling", status="needs_human", parent=parent)
    e.board.create("Ship it", **({"parent": parent} if parent else {}))  # open parent: the rules are unsure
    run_until_quiet(e)
    _with_lines(e)
    return remote, e


def test_unsure_model_yes_releases(cfg, tmp_path, unsure):
    remote, e = _merged_engine(cfg, tmp_path)
    calls = []
    e.release_model_fn = lambda p, m: calls.append((p, m)) or "YES: useful fix"
    cfg.git.release = "auto"
    e.tick(); e.tick()
    assert git("tag", "--list", cwd=remote) == "v0.1.0"
    assert len(calls) == 1 and calls[0][1] == cfg.models.small and "Ship it" in calls[0][0]
    assert any("small model: yes, useful fix" in m for m in _checks(e))
    rec = [d for d in e.store.decisions(limit=20) if d["kind"] == "release" and d["data"].get("prompt")][0]
    assert rec["data"]["prompt"] == calls[0][0]  # the exact input is stored
    from koi import ops_status
    assert "input sent to the model" in ops_status.decisions_text(e.store, kind="release") and "Ship it" in ops_status.decisions_text(e.store, kind="release")


def test_child_of_open_parent_waits_and_never_asks_the_model(cfg, tmp_path):
    """T-268/T-269 shape: the parent still has an open child, the merged child has an Unreleased line."""
    remote, e = _merged_engine(cfg, tmp_path)
    e.release_model_fn = lambda p, m: pytest.fail("model must not be asked")
    cfg.git.release = "auto"
    e.tick(); e.tick()
    assert git("tag", "--list", cwd=remote) == ""
    last = json.loads(e.store.get("release_last_decision"))
    assert last["action"] == "wait" and "still has open tickets" in last["reason"] and last["blocked"]


@pytest.mark.parametrize("answer", ["NO: too small", "garbage", RuntimeError("down")])
def test_unsure_model_no_or_error_waits_and_is_cached(cfg, tmp_path, answer, unsure):
    remote, e = _merged_engine(cfg, tmp_path)
    calls = []

    def fn(p, m):
        calls.append(1)
        if isinstance(answer, Exception):
            raise answer
        return answer

    e.release_model_fn = fn
    cfg.git.release = "auto"
    for _ in range(3):
        e.tick()
    assert git("tag", "--list", cwd=remote) == ""
    assert len(calls) == 1  # asked once for this set of merged tickets
    last = json.loads(e.store.get("release_last_decision"))
    assert last["action"] == "wait" and last["reason"]
    assert len([m for m in _checks(e) if m.startswith("wait: small model")]) == 1


def test_clear_rules_do_not_call_the_model(cfg, tmp_path):
    remote = _auto_setup(cfg, tmp_path)
    cfg.git.release_every = 1
    e = make_engine(cfg, changelog_agent)
    parent = e.board.create("Waiting for you", status="needs_human")
    e.board.create("Sibling", status="needs_human", parent=parent.id)
    e.release_model_fn = lambda p, m: pytest.fail("model must not be asked")
    e.board.create("Ship it", parent=parent.id)
    run_until_quiet(e)
    assert git("tag", "--list", cwd=remote) == ""  # the open parent holds it even with release_every=1
    assert any("still has open tickets" in m for m in _checks(e))


def test_manual_mode_records_but_never_releases(cfg, tmp_path):
    remote, e = _merged_engine(cfg, tmp_path, "manual")
    e.release_model_fn = lambda p, m: pytest.fail("manual mode does not ask the model")
    e.tick()
    assert git("tag", "--list", cwd=remote) == ""
    d = json.loads(e.store.get("release_last_decision"))
    assert d["action"] == "wait" and d["at"]
    assert e.release_text() == "released v0.1.0"  # the manual command still works


def test_manual_mode_idle_records_release_but_does_not_act(cfg, tmp_path):
    remote, e = _merged_engine(cfg, tmp_path, "manual", busy=False)
    e.tick()
    assert git("tag", "--list", cwd=remote) == ""
    d = json.loads(e.store.get("release_last_decision"))
    assert d["action"] == "release" and d["reason"] == "idle: no open tickets left"


def test_merge_into_work_branch_alone_does_not_self_update(cfg, tmp_path):
    _auto_setup(cfg, tmp_path)
    cfg.git.self_update = True
    cfg.git.release = "manual"
    e = make_engine(cfg, changelog_agent)
    e.board.create("Ship it")
    run_until_quiet(e)
    assert not e.self_updated


def test_idle_releases_at_once():
    docs = [RT("T-1", touches=["README.md"])]
    assert decide(docs, ["- docs: x"], R5, {}, idle=True) == Decision("release", "idle: no open tickets left")
    assert decide([RT("T-2", parent="T-1")], FIX, R5, {"T-1": ["T-3"]}, idle=True).action == "release"
    assert decide([RT("T-2")], FIX, ReleaseRules(0), {}, blocked_long=True).action == "release"
    assert decide([], [], R5, {}, idle=True).action == "wait"  # nothing unreleased
    half = decide([RT("T-2", ships_pending=["T-3"])], FIX, R5, {}, idle=True)
    assert half.action == "wait" and "T-3" in half.reason


def test_engine_idle_inputs(cfg):
    e = make_engine(cfg, changelog_agent)
    assert e._release_idle([]) == (True, False)
    for status in ("backlog", "planned", "in_progress", "review", "testing", "merging"):
        t = e.board.create("x", status=status)
        assert e._release_idle([e.board.get(t.id)]) == (False, False)
    stuck = e.board.create("y", status="needs_human")
    tk = e.board.get(stuck.id)
    assert e._release_idle([tk]) == (False, False)  # fresh
    tk.meta["updated"] = "2020-01-01 00:00"
    assert e._release_idle([tk]) == (False, True)
    cfg.git.release_idle_blocked_hours = 0
    assert e._release_idle([tk]) == (False, False)
    done = e.board.create("z", status="done")
    assert e._release_idle([e.board.get(done.id)]) == (True, False)


def test_idle_config_validation():
    from koi.config import GitConfig
    assert GitConfig().release_idle_blocked_hours == 24
    with pytest.raises(ValueError):
        GitConfig(release_idle_blocked_hours=-1)


def test_bug_fix_releases_at_once_but_waits_for_ships_with():
    bug = RT("T-9", kind="bug")
    d = decide([bug], FIX, R5, {}, commits=1)
    assert d == Decision("release", "hotfix: T-9 is a bug fix")
    # open parent and docs-only do not hold a bug back
    assert decide([RT("T-9", parent="T-1", touches=["README.md"], kind="bug")], FIX, R5, {"T-1": ["T-2"]}).action == "release"
    assert decide([RT("T-9", kind="bug", ships_pending=["T-8"])], FIX, R5, {}).action == "wait"


def test_engine_bug_ticket_releases_right_after_merge(cfg, tmp_path):
    remote = _auto_setup(cfg, tmp_path)
    cfg.git.release_every = 5
    e = make_engine(cfg, changelog_agent)
    e.board.create("Waiting for you", status="needs_human")
    e.release_model_fn = lambda p, m: pytest.fail("model must not be asked")
    bug = e.board.create("Fix crash", kind="bug")
    run_until_quiet(e)
    assert git("tag", "--list", cwd=remote) == "v0.1.0"
    assert any(m == f"release: hotfix: {bug.id} is a bug fix" for m in _checks(e))


def test_blocked_decision_flag():
    d = decide([RT("T-2", touches=["README.md"])], ["- docs: x"], R5, {})
    assert d.action == "wait" and d.blocked
    assert not decide([RT("T-2", ships_pending=["T-3"])], FIX, R5, {}).blocked  # never forced
    assert not decide([RT("T-2")], FIX, R5, {}).blocked


def test_max_wait_config_default_and_validation():
    from koi.config import GitConfig
    assert GitConfig().release_max_wait_days == 3  # old koi.yaml without the key
    GitConfig(release_max_wait_days=0)
    with pytest.raises(ValueError):
        GitConfig(release_max_wait_days=-1)


def test_max_wait_forces_release_of_finished_work(cfg):
    import datetime as dt
    e = make_engine(cfg, changelog_agent)
    blocked = release_decide.Decision("wait", "only docs, tests or chores so far", True)
    assert e._apply_max_wait(blocked).action == "wait"
    since = e.store.get("release_blocked_since")
    assert since  # clock started
    assert e._apply_max_wait(blocked).action == "wait" and e.store.get("release_blocked_since") == since
    old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=4)).isoformat()
    e.store.set("release_blocked_since", old)
    assert e._apply_max_wait(blocked).action == "release"
    cfg.git.release_max_wait_days = 0  # never force
    assert e._apply_max_wait(blocked).action == "wait"
    assert e._apply_max_wait(release_decide.Decision("wait", "x")).action == "wait"
    assert not e.store.get("release_blocked_since")  # unblocked: cleared


def test_release_info_real_last_tag_and_no_null(cfg, tmp_path):
    from koi.views.ticket import release_info
    _auto_setup(cfg, tmp_path)
    git("tag", "v0.1.0", cwd=cfg.repo)
    e = make_engine(cfg, changelog_agent)
    e.store.set("release_blocked_since", "2026-12-01T10:00:00+00:00")
    info = release_info(cfg, e.store, e.board)
    assert info["last_tag"] == "v0.1.0" and info["last_date"]
    assert info["blocked_since"] == "2026-12-01T10:00:00+00:00" and info["mode"] == cfg.git.release


def test_debounce_config_default_and_validation():
    from koi.config import GitConfig
    assert GitConfig().release_debounce_minutes == 10  # old koi.yaml without the key
    GitConfig(release_debounce_minutes=0)
    with pytest.raises(ValueError):
        GitConfig(release_debounce_minutes=-1)


def test_engine_debounce_one_wait_then_one_release(cfg, tmp_path):
    import datetime as dt
    remote = _auto_setup(cfg, tmp_path)
    cfg.git.release_debounce_minutes = 10
    e = make_engine(cfg, changelog_agent)
    e.board.create("Waiting for you", status="needs_human")
    e.release_model_fn = lambda p, m: pytest.fail("model must not be asked")
    t = e.board.create("Ship it")
    run_until_quiet(e)
    assert git("tag", "--list", cwd=remote) == ""
    waits = [m for m in _checks(e) if "debounce" in m]
    assert len(waits) == 1 and waits[0].startswith(f"wait: feature {t.id} finished")
    old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=11)).isoformat()
    e.store.set("release_last_merge_at", old)
    e.tick()
    assert git("tag", "--list", cwd=remote) == "v0.1.0"
    assert any(m == f"release: feature {t.id} finished" for m in _checks(e))


def test_release_every_does_not_release_children_of_an_open_parent():
    from koi import release_decide
    ts = [release_decide.ReleaseTicket(f"T-27{i}", "x", "T-252", ["src/a.py"], [], "feature") for i in range(5)]
    d = release_decide.decide(ts, ["- a"], release_decide.ReleaseRules(5), {"T-252": ["T-270"]})
    assert d.action == "wait" and d.blocked and "still has open tickets" in d.reason


def test_wait_names_the_tickets_it_waits_for(cfg, tmp_path):
    """T-188: Needs you reads them to say what holds the next release."""
    assert decide([RT("T-2", ships_pending=["T-3"])], FIX, R5, {}).waits_for == ("T-3",)
    assert decide([RT("T-2", parent="T-1")], FIX, R5, {"T-1": ["T-4", "T-5"]}).waits_for == ("T-4", "T-5")
    _, e = _merged_engine(cfg, tmp_path)
    cfg.git.release = "auto"
    e.tick()
    last = json.loads(e.store.get("release_last_decision"))
    assert last["waits_for"]
    old = {k: v for k, v in last.items() if k != "waits_for"}
    e.store.set("release_last_decision", json.dumps(old))  # stored by an older koi: checked again
    e.tick()
    assert json.loads(e.store.get("release_last_decision"))["waits_for"] == last["waits_for"]
