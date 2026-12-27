"""T-322: Docker failing inside a test command (exit 125 + daemon error) is infra, not a failing ticket."""
from conftest import git, settle
from koi import runner_health
from test_merge_background import _pending
from test_hotfix_lane import _released
from workflows import old_roles

VETH = ("docker: Error response from daemon: failed to set up container networking: veth pair interfaces: "
        "operation not supported")


def test_infra_result():
    assert runner_health.infra_result(125, VETH).kind == "network"
    assert runner_health.infra_result(1, "permission denied") is None
    assert runner_health.infra_result(1, VETH) is None
    assert runner_health.infra_result(125, "unknown flag: --bogus") is None


def _closed(e):
    """How many times the gate closed (one alert each); other runner_gate events are only log lines."""
    return sum(ev["kind"] == "runner_gate" and ev["message"].startswith("closed:") for ev in e.store.events(200))


def test_merge_waits_while_docker_is_broken_then_succeeds(cfg, tmp_path):
    cfg.runner.kind = "docker"
    e, t, remote = _pending(cfg, tmp_path)
    e.runner.command_gate.set()
    e.runner.verify_result = (125, VETH)
    before = git("rev-parse", "main", cwd=remote)
    e.merge(t)
    settle(e)
    cur = e.board.get(t.id)
    assert cur.status == "ready_to_merge" and not e._merges
    assert int(cur.meta.get("bounces") or 0) == 0 and int(cur.meta.get("attempts") or 0) == 0
    assert runner_health.load_gate()["closed"] and git("rev-parse", "main", cwd=remote) == before
    assert _closed(e) == 1
    ran = len(e.runner.verified)
    assert e.merge(e.board.get(t.id)) is False and len(e.runner.verified) == ran  # gate closed: no new test run
    runner_health.open_gate()
    e.runner.verify_result = (0, "ok")
    e.merge(e.board.get(t.id))
    settle(e)
    assert e.board.get(t.id).status == "done" and git("rev-parse", "main", cwd=remote) != before


def test_exit_125_without_daemon_message_is_a_normal_failure(cfg, tmp_path):
    cfg.runner.kind = "docker"
    e, t, remote = _pending(cfg, tmp_path)
    e.runner.command_gate.set()
    e.runner.verify_result = (125, "unknown flag")
    e.merge(t)
    settle(e)
    assert e.board.get(t.id).status != "ready_to_merge" and not runner_health.load_gate().get("closed")


def test_hotfix_waits_on_docker_failure(cfg, tmp_path):
    cfg.runner.kind = "docker"
    cfg.git.check_command = "off"
    remote, e = _released(cfg, tmp_path)
    import json
    e.store.set("unreleased_tickets", json.dumps(["T-90"]))
    cfg.git.verify_command = "make test"
    e.runner.verify_result = (125, VETH)
    t = e.board.create("Fix crash", hotfix=True)
    for _ in range(10):
        e.tick()
        settle(e)
    assert e.board.get(t.id).status == "ready_to_merge"
    assert git("tag", "-l", "v0.1.1", cwd=remote) == "" and runner_health.load_gate()["closed"]


def test_check_job_waits_on_docker_failure_then_reruns(cfg):
    cfg.workflow = old_roles()
    import json
    from test_engine_check import _flow
    cfg.runner.kind = "docker"
    e, t = _flow(cfg, auto_merge=False)
    e.runner.verify_result = (125, VETH)
    for _ in range(12):
        e.tick()
        settle(e)
        if e.runner.verified:
            break
    assert e.runner.verified == ["make test"]
    cur = e.board.get(t.id)
    assert cur.status == "testing" and int(cur.meta.get("bounces") or 0) == 0
    st = json.loads(e.store.get(f"check:{t.id}"))
    assert st["tries"] == 0 and runner_health.load_gate()["closed"]
    assert _closed(e) == 1
    st["after"] = 0
    e.store.set(f"check:{t.id}", json.dumps(st))
    e.tick()
    settle(e)
    assert e.runner.verified == ["make test"]  # gate closed: no rerun
    runner_health.open_gate()
    e.runner.verify_result = (0, "ok")
    e.tick()
    settle(e)
    assert e.runner.verified == ["make test", "make test"]
    assert e.board.get(t.id).status == "ready_to_merge" and e.store.get(f"check:{t.id}") is None


def test_release_stops_on_docker_failure_without_tag(cfg, tmp_path):
    import json
    import pytest
    from koi import release as rel
    from test_engine import happy_agent, make_engine
    from test_release import _dev_setup
    cfg.runner.kind = "docker"
    remote = _dev_setup(cfg, tmp_path)
    cfg.git.verify_command = "pytest"
    e = make_engine(cfg, happy_agent)
    e.store.set("unreleased_tickets", json.dumps(["T-404"]))
    e.runner.verify_result = (125, VETH)
    with pytest.raises(rel.ReleaseError, match="Docker cannot start containers"):
        e.release()
    assert git("tag", "--list", cwd=remote) == "" and runner_health.load_gate()["closed"]
