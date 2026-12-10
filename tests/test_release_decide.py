"""When to release: the pure `decide()` rules and the engine's release check (rules, model, manual mode)."""

import json

import pytest

from conftest import git
from koi import release as rel
from koi.release import Decision, ReleaseRules, ReleaseTicket as RT, decide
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
    assert decide([RT("T-1", touches=["src/a.py"])], FIX, R5, {}).action == "unsure"
    many = [RT(f"T-{i}") for i in range(6)]
    assert decide(many, ["- docs: x"], R5, {}).action == "wait"  # docs-only beats the count


def test_n_tickets_release():
    d = decide([RT(f"T-{i}") for i in range(5)], FIX, R5, {})
    assert d.action == "release" and "5 tickets" in d.reason
    assert decide([RT(f"T-{i}") for i in range(4)], FIX, R5, {}).action == "unsure"
    assert decide([RT(f"T-{i}") for i in range(9)], FIX, ReleaseRules(0), {}).action == "unsure"  # 0 = off


def test_finished_idea_releases_and_open_child_waits():
    assert decide([RT("T-2", parent="T-1")], FIX, R5, {}).action == "release"
    d = decide([RT("T-2", parent="T-1")], FIX, R5, {"T-1": ["T-3"]})
    assert d.action == "wait" and "T-3" in d.reason


def test_incomplete_ships_with_group_waits():
    d = decide([RT("T-2", ships_pending=["T-3"])], FIX, R5, {})
    assert d.action == "wait" and "T-3" in d.reason


def test_ambiguous_is_unsure():
    assert decide([RT("T-1")], FIX, R5, {}).action == "unsure"


def test_parse_answer():
    assert rel.parse_answer("YES: complete set") == (True, "complete set")
    assert rel.parse_answer("no - too small\nmore") == (False, "too small")
    assert rel.parse_answer("maybe") is None and rel.parse_answer(None) is None


def _checks(e):
    return [ev["message"] for ev in e.store.events(200) if ev["kind"] == "release_check"]


def _merged_engine(cfg, tmp_path, mode="manual", busy=True):
    remote = _auto_setup(cfg, tmp_path)
    cfg.git.release = mode
    e = make_engine(cfg, changelog_agent)
    if busy:  # a fresh needs_human ticket: not idle, so the normal rules apply
        e.board.create("Waiting for you", status="needs_human")
    e.board.create("Ship it")
    run_until_quiet(e)
    return remote, e


def test_unsure_model_yes_releases(cfg, tmp_path):
    remote, e = _merged_engine(cfg, tmp_path)
    calls = []
    e.release_model_fn = lambda p, m: calls.append((p, m)) or "YES: useful fix"
    cfg.git.release = "auto"
    e.tick(); e.tick()
    assert git("tag", "--list", cwd=remote) == "v0.1.0"
    assert len(calls) == 1 and calls[0][1] == cfg.models.small and "Ship it" in calls[0][0]
    assert any("small model: yes, useful fix" in m for m in _checks(e))


@pytest.mark.parametrize("answer", ["NO: too small", "garbage", RuntimeError("down")])
def test_unsure_model_no_or_error_waits_and_is_cached(cfg, tmp_path, answer):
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
    e.board.create("Waiting for you", status="needs_human")
    e.release_model_fn = lambda p, m: pytest.fail("model must not be asked")
    e.board.create("Ship it")
    run_until_quiet(e)
    assert git("tag", "--list", cwd=remote) == "v0.1.0"
    assert any(m.startswith("release: 1 tickets are waiting") for m in _checks(e))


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
    assert d["action"] == "release" and d["reason"] == "no open tickets left"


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
    assert decide(docs, ["- docs: x"], R5, {}, idle=True) == Decision("release", "no open tickets left")
    assert decide([RT("T-2", parent="T-1")], FIX, R5, {"T-1": ["T-3"]}, idle=True).action == "release"
    assert decide([RT("T-2")], FIX, ReleaseRules(0), {}, blocked_long=True).action == "release"
    assert decide([RT("T-2")], FIX, R5, {}).action == "unsure"  # defaults keep the old rules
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
    assert d == Decision("release", "T-9 is a bug fix")
    # open parent and docs-only do not hold a bug back
    assert decide([RT("T-9", parent="T-1", touches=["README.md"], kind="bug")], FIX, R5, {"T-1": ["T-2"]}).action == "release"
    assert decide([RT("T-9", kind="bug", ships_pending=["T-8"])], FIX, R5, {}).action == "wait"
    assert decide([RT("T-9")], FIX, R5, {}).action == "unsure"


def test_engine_bug_ticket_releases_right_after_merge(cfg, tmp_path):
    remote = _auto_setup(cfg, tmp_path)
    cfg.git.release_every = 5
    e = make_engine(cfg, changelog_agent)
    e.board.create("Waiting for you", status="needs_human")
    e.release_model_fn = lambda p, m: pytest.fail("model must not be asked")
    bug = e.board.create("Fix crash", kind="bug")
    run_until_quiet(e)
    assert git("tag", "--list", cwd=remote) == "v0.1.0"
    assert any(m == f"release: {bug.id} is a bug fix" for m in _checks(e))


def test_blocked_decision_flag():
    d = decide([RT("T-2", parent="T-1")], FIX, R5, {"T-1": ["T-3"]})
    assert d.action == "wait" and d.blocked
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
    blocked = rel.Decision("wait", "T-1 still has open work: T-3", True)
    assert e._apply_max_wait(blocked).action == "wait"
    since = e.store.get("release_blocked_since")
    assert since  # clock started
    assert e._apply_max_wait(blocked).action == "wait" and e.store.get("release_blocked_since") == since
    old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=4)).isoformat()
    e.store.set("release_blocked_since", old)
    assert e._apply_max_wait(blocked).action == "release"
    cfg.git.release_max_wait_days = 0  # never force
    assert e._apply_max_wait(blocked).action == "wait"
    assert e._apply_max_wait(rel.Decision("wait", "x")).action == "wait"
    assert not e.store.get("release_blocked_since")  # unblocked: cleared


def test_release_info_real_last_tag_and_no_null(cfg, tmp_path):
    from koi.web.server import release_info
    _auto_setup(cfg, tmp_path)
    git("tag", "v0.1.0", cwd=cfg.repo)
    e = make_engine(cfg, changelog_agent)
    e.store.set("release_blocked_since", "2026-12-01T10:00:00+00:00")
    info = release_info(cfg, e.store, e.board)
    assert info["last_tag"] == "v0.1.0" and info["last_date"]
    assert info["blocked_since"] == "2026-12-01T10:00:00+00:00" and info["max_wait_days"] == 3
    assert info["work_branch"] and info["release_branch"]
