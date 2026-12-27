"""koi runs the full suite once after the tester passes (no AI, no agent slot); merge reuses a matching result."""
import datetime as dt
import json

import pytest

from conftest import git, settle
from test_engine import happy_agent, make_engine, run_until_quiet
from workflows import old_roles

pytestmark = pytest.mark.usefixtures("manual_release")


@pytest.fixture(autouse=True)
def old_workflow(cfg):
    """The full check runs after the tester passes."""
    cfg.workflow = old_roles()


def _flow(cfg, auto_merge=True, **git_cfg):
    cfg.git.verify_command = "make test"
    cfg.git.auto_merge = auto_merge
    for k, v in git_cfg.items():
        setattr(cfg.git, k, v)
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Add feature")
    return e, t


def _to_testing_pass(e, ticks=12):
    for _ in range(ticks):
        e.tick()
        settle(e)
        if e.runner.verified:
            return


def test_check_runs_in_koi_then_merge_reuses_it(cfg):
    e, t = _flow(cfg)
    run_until_quiet(e)
    t = e.board.get(t.id)
    assert t.status == "done"
    assert e.runner.verified == ["make test"]  # once: the merge did not run it again
    assert [r for r, _ in e.runner.started] == ["planner", "programmer", "reviewer", "tester"]
    why = " ".join(d["reason"] for d in e.store.decisions(t.id))
    assert "verify reused from koi check 1" in why and "full check passed" in why
    assert e.store.get(f"check_result:{t.id}") is None and e.store.get(f"check:{t.id}") is None
    m = next(d for d in e.store.decisions(t.id) if d["kind"] == "merge")["data"]
    assert m["verify"] == "reused" and m["saved_s"] == 0 and "push" in m["timings"] and "verify" not in m["timings"]


def test_check_failure_bounces_with_output(cfg):
    e, t = _flow(cfg, auto_merge=False)
    e.runner.verify_result = (1, "FAILED tests/test_x.py::test_y\n")
    run_until_quiet(e, 10)
    t = e.board.get(t.id)
    assert t.status == "in_progress" or "programmer" in [r for r, _ in e.runner.started][3:]
    text = "\n".join(p.read_text() for p in e.board.handoffs(t.id))
    assert "full check failed" in text and "test_x.py::test_y" in text
    assert e.store.get(f"check:{t.id}") is None


def test_check_takes_no_agent_slot_and_blocks_second_tester(cfg):
    import threading
    e, t = _flow(cfg, auto_merge=False)
    e.runner.command_gate = threading.Event()
    for _ in range(8):
        e.tick()
        if e.store.get(f"check:{t.id}"):
            break
    assert e.store.get(f"check:{t.id}") and e.board.get(t.id).status == "testing"
    assert e.store.active_runs() == []
    assert {"kind": "check", "ticket": t.id, "state": "running the full check"} in e.background_state()
    n = len(e.runner.started)
    e.tick(); e.tick()
    assert len(e.runner.started) == n  # no second tester
    e.runner.command_gate.set()
    settle(e)
    assert e.board.get(t.id).status == "ready_to_merge"


def test_install_failure_does_not_bounce_then_needs_human(cfg):
    e, t = _flow(cfg, auto_merge=False)
    e.runner.verify_result = (3, "no network")
    for _ in range(8):
        e.tick(); settle(e)
        if e.store.get(f"check:{t.id}"):
            break
    for i in range(3):
        st = json.loads(e.store.get(f"check:{t.id}") or "null")
        if st is None:
            break
        assert e.board.get(t.id).status == "testing"
        st["after"] = 0
        e.store.set(f"check:{t.id}", json.dumps(st))
        e.tick(); settle(e)
    assert e.board.get(t.id).status == "needs_human"
    assert e.runner.verified.count("make test") == 3


def test_stale_check_is_discarded(cfg):
    import threading
    e, t = _flow(cfg, auto_merge=False)
    e.runner.command_gate = threading.Event()
    for _ in range(8):
        e.tick()
        if e.store.get(f"check:{t.id}"):
            break
    branch = e.board.get(t.id).meta["branch"]
    git("checkout", "-q", branch, cwd=cfg.repo)
    (cfg.repo / "late.py").write_text("x = 1\n")
    git("add", ".", cwd=cfg.repo); git("commit", "-q", "-m", "late", cwd=cfg.repo)
    git("checkout", "-q", "main", cwd=cfg.repo)
    e.runner.command_gate.set()
    settle(e)
    assert e.board.get(t.id).status == "testing" and e.store.get(f"check:{t.id}") is None
    assert any(ev["kind"] == "check_stale" for ev in e.store.events(50))


def test_moved_base_verifies_again(cfg):
    e, t = _flow(cfg)
    e.cfg.git.auto_merge = False  # stop at ready_to_merge
    run_until_quiet(e)
    assert e.board.get(t.id).status == "ready_to_merge"
    (cfg.repo / "other.py").write_text("y = 2\n")
    git("add", ".", cwd=cfg.repo); git("commit", "-q", "-m", "base moved", cwd=cfg.repo)
    assert e.runner.verified == ["make test"]
    e.merge(e.board.get(t.id)); settle(e)
    assert e.runner.verified == ["make test"]  # separate files: the passed check still counts
    assert e.board.get(t.id).status == "done"


def test_different_command_verifies_again(cfg):
    e, t = _flow(cfg, check_command="make full")
    e.cfg.git.auto_merge = False
    run_until_quiet(e)
    e.cfg.git.auto_merge = True
    e.merge(e.board.get(t.id)); settle(e)
    assert e.runner.verified == ["make full", "make test"]


def test_no_command_flow_is_unchanged(cfg):
    cfg.git.verify_command = None
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Add feature")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "ready_to_merge" and e.runner.verified == []


def test_restart_resumes_pending_check(cfg):
    import threading
    e, t = _flow(cfg, auto_merge=False)
    e.runner.command_gate = threading.Event()
    for _ in range(8):
        e.tick()
        if e.store.get(f"check:{t.id}"):
            break
    saved = e.store.get(f"check:{t.id}")
    e.runner.command_gate.set(); settle(e)
    assert e.board.get(t.id).status == "ready_to_merge"
    # a restarted koi: the state is there, the pool and `_checks` are empty
    e.board.update(t.id, status="testing")
    e.store.set(f"check:{t.id}", saved)
    e.resume_checks(); settle(e)
    assert e.board.get(t.id).status == "ready_to_merge" and e.runner.verified == ["make test"] * 2


CI_YML = "jobs:\n  t:\n    steps:\n      - run: pip install -e .\n      - run: make test\n"


def _add_ci(cfg):
    d = cfg.repo / ".github" / "workflows"
    d.mkdir(parents=True)
    (d / "ci.yml").write_text(CI_YML)
    git("add", ".", cwd=cfg.repo); git("commit", "-q", "-m", "ci", cwd=cfg.repo)


def test_auto_check_command(cfg):
    e, _ = _flow(cfg)
    assert e._check_command() == "make test"  # no CI: verify_command
    _add_ci(cfg)
    assert e._check_command() == "koi ci-check"
    cfg.git.check_command = "make full"
    assert e._check_command() == "make full"
    cfg.git.check_command = "off"
    assert e._check_command() == ""


def test_ci_check_covering_verify_is_reused(cfg):
    _add_ci(cfg)
    e, t = _flow(cfg)
    e.runner.verify_result = (0, 'CI parity OK: python 3.11\nkoi-ci-covers: ["make test"]')
    run_until_quiet(e)
    assert e.board.get(t.id).status == "done"
    assert [c.split(" --cpus ")[0] for c in e.runner.verified] == ["koi ci-check"]  # merge did not verify again


def test_ci_check_not_covering_verify_verifies_again(cfg):
    _add_ci(cfg)
    e, t = _flow(cfg)
    e.runner.verify_result = (0, 'CI parity OK\nkoi-ci-covers: ["make other"]')
    run_until_quiet(e)
    assert [c.split(" --cpus ")[0] for c in e.runner.verified] == ["koi ci-check", "make test"]


def test_old_record_without_covers_needs_same_cmd(cfg):
    _add_ci(cfg)
    e, t = _flow(cfg)
    e.runner.verify_result = (0, "CI parity OK")  # no covers line
    run_until_quiet(e)
    assert [c.split(" --cpus ")[0] for c in e.runner.verified] == ["koi ci-check", "make test"]


def test_exit_4_does_not_bounce(cfg):
    _add_ci(cfg)
    e, t = _flow(cfg)
    e.runner.verify_result = lambda c: (4, "MISSING: python 3.13") if c.startswith("koi ci-check") else (0, "")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "done"
    assert [c.split(" --cpus ")[0] for c in e.runner.verified] == ["koi ci-check", "make test"]
    assert "parity not verified" in " ".join(d["reason"] for d in e.store.decisions(t.id))


def test_ci_check_gets_the_verify_cpus(cfg):
    _add_ci(cfg)
    cfg.limits.verify_cpus = "6"
    e, t = _flow(cfg)
    e.runner.verify_result = (0, 'CI parity OK\nkoi-ci-covers: ["make test"]')
    run_until_quiet(e)
    assert e.runner.verified == ["koi ci-check --cpus 6"]  # CI versions share 6 CPUs, not an agent's 2


def test_timeout_retries_without_ai_then_needs_human(cfg):
    e, t = _flow(cfg, auto_merge=False)
    e.runner.verify_result = (124, "timed out after 1200s")
    for _ in range(8):
        e.tick(); settle(e)
        if e.store.get(f"check:{t.id}"):
            break
    roles = [r for r, _ in e.runner.started]
    for i in range(3):
        st = json.loads(e.store.get(f"check:{t.id}") or "null")
        if st is None:
            break
        assert e.board.get(t.id).status == "testing"
        st["after"] = 0
        e.store.set(f"check:{t.id}", json.dumps(st))
        e.tick(); settle(e)
    assert e.board.get(t.id).status == "needs_human"
    assert e.runner.verified.count("make test") == 3
    assert [r for r, _ in e.runner.started] == roles  # never sent back to the programmer
    assert any(d["kind"] == "check" and "timed out" in d["reason"] for d in e.store.decisions(t.id))


def test_one_check_at_a_time(cfg):
    import threading
    cfg.limits.max_checks = 1
    e, t = _flow(cfg, auto_merge=False)
    u = e.board.create("Second")
    e.runner.command_gate = threading.Event()
    for tk in (t, u):
        e.board.update(tk.id, status="testing")
        e.store.set(f"check:{tk.id}", json.dumps({"sha": "x", "tree": "y", "cmd": "make test", "tries": 0,
                                                    "after": 0}))
    e.resume_checks()
    assert len(e._checks) == 1  # the other waits its turn
    e.runner.command_gate.set()
    settle(e)
    cfg.limits.max_checks = 2
    e.store.set(f"check:{t.id}", json.dumps({"sha": "x", "tree": "y", "cmd": "make test", "tries": 0, "after": 0}))
    e.store.set(f"check:{u.id}", json.dumps({"sha": "x", "tree": "y", "cmd": "make test", "tries": 0, "after": 0}))
    e.runner.command_gate = threading.Event()
    e._checks.clear()
    e.resume_checks()
    assert len(e._checks) == 2
    e.runner.command_gate.set()
    settle(e)


def _unverified_flow(cfg, koi_repo):
    from koi import autoideas
    _add_ci(cfg)
    cfg.auto_ideas.outcome_streak = 1
    cfg.auto_ideas.koi_project = koi_repo
    cfg.auto_ideas.max_per_day = cfg.auto_ideas.max_open = 50
    e, t = _flow(cfg)
    e.runner.verify_result = lambda c: (4, "MISSING: python 3.13") if c.startswith("koi ci-check") else (0, "")
    # the paused-only doctor scan must not be needed: the per-tick outcome scan raises the alert on a running koi
    e.store.set("health_scan_t", dt.datetime.now(dt.timezone.utc).isoformat())
    run_until_quiet(e)
    assert not e.is_paused()
    e.tick()
    return e, autoideas


def test_unverified_check_streak_files_koi_ticket(cfg):
    e, autoideas = _unverified_flow(cfg, True)
    assert any(a["text"].startswith("full check not running") for a in autoideas.cached_alerts(e.store))
    assert any(t.title.startswith("koi-autogenerated: koi health: full check not running") for t in e.board.tickets())
    # a later success clears the alert
    from koi import routines
    routines.report(e, "full_check", True, "passed")
    assert not any(a["key"] == "outcome:full_check" for a in autoideas.cached_alerts(e.store))


def test_outcome_scan_keeps_doctor_alerts_and_files_once(cfg):
    import json
    from koi import autoideas, routines
    cfg.auto_ideas.outcome_streak = 2
    cfg.auto_ideas.koi_project = True
    cfg.auto_ideas.max_per_day = cfg.auto_ideas.max_open = 50
    e, _ = _flow(cfg)
    doc = {"key": "health:docker", "text": "docker: not running", "severity": "doctor"}
    e.store.set(autoideas.HEALTH_KEY, json.dumps([doc]))
    for _ in range(2):
        routines.report(e, "full_check", False, "CI parity not verified (exit 4)", kind="unverified")
    e._scan_outcomes()
    e._scan_outcomes()  # unchanged alerts: no second filing, no dedupe log
    keys = [a["key"] for a in autoideas.cached_alerts(e.store)]
    assert keys == ["health:docker", "outcome:full_check"]
    filed = [t for t in e.board.tickets() if "full check not running" in t.title]
    assert len(filed) == 1 and "koi saw this again" not in e.board.get(filed[0].id).body
    routines.report(e, "full_check", True, "passed")
    e._scan_outcomes()
    assert [a["key"] for a in autoideas.cached_alerts(e.store)] == ["health:docker"]


def test_code_kind_leaves_streak(cfg):
    from koi import autoideas, routines
    e, _ = _flow(cfg)
    routines.report(e, "auto_release", False, "git push failed")
    routines.report(e, "auto_release", False, "tests failing", kind="code")
    routines.report(e, "auto_release", False, "git push failed")
    assert [a["key"] for a in autoideas.outcome_alerts(e.store, 2)] == ["outcome:auto_release"]


def test_unverified_check_streak_no_ticket_on_other_repo(cfg):
    e, autoideas = _unverified_flow(cfg, False)
    assert any(a["text"].startswith("full check not running") for a in autoideas.cached_alerts(e.store))
    assert not any("koi health" in t.title for t in e.board.tickets())


def test_koi_up_loop_starts_waiting_checks(cfg):
    """T-337: under `koi up` (Supervisor.tick) a waiting full check starts without another tester passing."""
    import threading
    from koi import config as config_mod, supervisor
    e, t = _flow(cfg, auto_merge=False)
    e.runner.command_gate = threading.Event()
    for _ in range(8):
        e.tick()
        if e.store.get(f"check:{t.id}"):
            break
    saved = e.store.get(f"check:{t.id}")
    e.runner.command_gate.set(); settle(e)
    # as after a restart (or while another check ran): the check waits, nothing else happens
    e.board.update(t.id, status="testing")
    e.store.set(f"check:{t.id}", saved)
    sup = supervisor.Supervisor(gcfg=config_mod.GlobalConfig(), smoke_fn=lambda *a, **k: {"ok": True})
    sup.engines = {cfg.name: e}
    sup.process_requests = sup.refresh_projects = sup.write_state = lambda *a, **k: None
    sup.tick(); settle(e)
    assert e.runner.verified.count("make test") == 2 and e.board.get(t.id).status == "ready_to_merge"
