"""Model routing, re-planning instead of asking a human, auto-merge and the idle state."""

import pytest

from conftest import git, write_result
from koi import detect
from test_engine import happy_agent, make_engine, run_until_quiet
from workflows import old_roles

pytestmark = pytest.mark.usefixtures("manual_release")


# ------------------------------------------------------------------ routing
def test_routing_by_complexity_and_escalation(cfg, cost_bias):
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Small fix", complexity="small")
    assert e.model_for(t, "programmer") == "haiku"
    assert e.model_for(t, "reviewer") == "haiku"
    assert e.model_for(t, "planner") == "sonnet"
    t = e.board.update(t.id, attempts=1)
    assert e.model_for(t, "programmer") == "sonnet"  # the last allowed attempt (max_attempts 2) always runs one tier up (T-358)
    t = e.board.update(t.id, attempts=2)
    assert e.model_for(t, "programmer") == "sonnet"
    t = e.board.update(t.id, attempts=1, bounces=3)
    assert e.model_for(t, "programmer") == "opus"  # capped at the top tier
    big = e.board.create("Big feature", complexity="large")
    assert e.model_for(big, "programmer") == "sonnet"  # cheap default: large -> medium
    assert e.model_for(big, "planner") == "opus"
    assert e.model_for(big, "tester") == "sonnet"


def test_fixed_models_win(cfg):
    cfg.roles["tester"].model = "sonnet"
    e = make_engine(cfg, happy_agent)
    t = e.board.create("x", complexity="small", model="auto")
    assert e.model_for(t, "tester") == "sonnet"
    t = e.board.update(t.id, model="opus")
    assert e.model_for(t, "programmer") == "opus"


def test_planner_complexity_is_recorded_and_used(cfg):
    cfg.workflow = old_roles()
    def agent(role, spec):
        if role == "planner":
            write_result(spec, {"status": "success", "next_role": "programmer", "complexity": "small", "summary": "p"})
        else:
            happy_agent(role, spec)

    e = make_engine(cfg, agent)
    t = e.board.create("Tiny")
    run_until_quiet(e, 3)
    assert e.board.get(t.id).meta["complexity"] == "small"
    models = {r["role"]: r["model"] for r in e.store.runs(t.id)}
    assert models["planner"] == "sonnet" and models["programmer"] == "haiku"


# ---------------------------------------------------------------- autonomy
def test_agent_question_goes_back_to_the_ideas_stage_not_to_a_human(cfg):
    asked = []

    def agent(role, spec):
        if role == "builder" and not asked:
            asked.append(1)
            write_result(spec, {"status": "needs_human", "questions": ["blue or green?"], "summary": "?"})
        else:
            happy_agent(role, spec)

    e = make_engine(cfg, agent)
    t = e.board.create("Colour")
    run_until_quiet(e)
    t = e.board.get(t.id)
    assert t.status == "ready_to_merge"
    assert t.meta["replans"] == 1
    roles = [r for r, _ in e.runner.started]
    assert roles == ["builder", "builder", "reviewer"]
    assert any(h.name.endswith("coordinator.md") for h in e.board.handoffs(t.id))


def test_human_only_questions_still_reach_the_human(cfg):
    def agent(role, spec):
        if role == "builder":
            write_result(spec, {"status": "needs_human", "human_only": True, "questions": ["spend $500?"]})
        else:
            happy_agent(role, spec)

    e = make_engine(cfg, agent)
    t = e.board.create("Expensive")
    run_until_quiet(e, 6)
    assert e.board.get(t.id).status == "needs_human"


def test_stuck_ticket_is_replanned_then_escalated(cfg):
    cfg.limits.max_replans = 1

    def agent(role, spec):
        if role == "builder":
            (spec.workdir / "out" / "stream.jsonl").write_text(""); (spec.workdir / "out" / "exit_code").write_text("1")  # always crashes
        else:
            happy_agent(role, spec)

    e = make_engine(cfg, agent)
    t = e.board.create("Hard")
    run_until_quiet(e, 15)
    t = e.board.get(t.id)
    assert t.status == "needs_human"
    assert t.meta["replans"] == 1
    assert [r for r, _ in e.runner.started] == ["builder"] * 2 * cfg.limits.max_attempts  # both plans were tried


# -------------------------------------------------------------- auto-merge
def _with_remote(cfg, tmp_path):
    remote = tmp_path / "remote.git"
    git("init", "-q", "--bare", "-b", "main", str(remote), cwd=tmp_path)
    git("remote", "add", "origin", str(remote), cwd=cfg.repo)
    git("push", "-q", "-u", "origin", "main", cwd=cfg.repo)
    cfg.git.push = True
    cfg.git.auto_merge = True
    return remote


def test_auto_merge_pushes_to_main_and_cleans_up(cfg, tmp_path):
    remote = _with_remote(cfg, tmp_path)
    cfg.git.verify_command = "python3 -m pytest -q"
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Ship it")
    run_until_quiet(e)
    t = e.board.get(t.id)
    assert t.status == "done" and t.meta["merged"]
    assert e.runner.verified == [detect.parallel_verify("python3 -m pytest -q", detect.verify_cpu_count(cfg.limits.verify_cpus))]
    assert "feature.py" in git("ls-tree", "--name-only", "main", cwd=remote)
    heads = git("ls-remote", "--heads", str(remote), cwd=cfg.repo)
    assert "koi/" not in heads  # merged branch deleted
    assert git("log", "-1", "--format=%s", "main", cwd=remote).startswith(f"{t.id}: Ship it")
    # the clean local checkout of main was fast-forwarded
    assert (cfg.repo / "feature.py").exists()


def test_failed_verification_sends_ticket_back(cfg, tmp_path):
    cfg.git.check_command = "off"  # these tests are about the merge-time verify
    remote = _with_remote(cfg, tmp_path)
    cfg.git.verify_command = "make test"
    e = make_engine(cfg, happy_agent)
    e.runner.verify_result = (1, "1 failed")
    t = e.board.create("Breaks main")
    for _ in range(2):  # builder, reviewer
        e.tick()
    e.tick()
    t = e.board.get(t.id)
    assert t.status == "in_progress" and t.meta["bounces"] == 1
    assert "feature.py" not in git("ls-tree", "--name-only", "main", cwd=remote)
    assert "1 failed" in e.board.handoffs(t.id)[-1].read_text()


def test_merge_conflict_sends_ticket_back_to_rebase(cfg, tmp_path):
    _with_remote(cfg, tmp_path)
    cfg.limits.conflict_resolver = False  # today's path; the resolver is tested in test_conflicts.py
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Conflicts")
    for _ in range(2):  # builder finished, reviewer started
        e.tick()
    # meanwhile someone changes the same file on main
    other = tmp_path / "other"
    git("clone", "-q", str(tmp_path / "remote.git"), str(other), cwd=tmp_path)
    git("config", "user.name", "o", cwd=other)
    git("config", "user.email", "o@o", cwd=other)
    (other / "feature.py").write_text("print('theirs')\n")
    git("add", ".", cwd=other)
    git("commit", "-q", "-m", "theirs", cwd=other)
    git("push", "-q", "origin", "main", cwd=other)
    for _ in range(3):
        e.tick()
    t = e.board.get(t.id)
    assert t.status in ("in_progress", "review")
    assert any("Merge conflict" in h.read_text() for h in e.board.handoffs(t.id))


# --------------------------------------------------------------------- idle
def test_idle_is_reported_once(cfg):
    e = make_engine(cfg, happy_agent)
    e.tick()
    assert e.project_state()[0] == "idle"
    t = e.board.create("Question", status="needs_human")
    e.tick()
    assert e.project_state()[0] == "blocked"
    e.board.update(t.id, status="done")
    e.tick()
    e.tick()
    idle_events = [r for r in e.store.events(50) if "Send me an idea" in r["message"]]
    assert len(idle_events) == 1


def test_blocked_state_when_only_human_tickets_remain(cfg):
    e = make_engine(cfg, happy_agent)
    e.board.create("Q", status="needs_human")
    assert e.project_state()[0] == "blocked"


def _tiers(e, t, role, n=5):
    out = []
    for f in range(n):
        t = e.board.update(t.id, attempts=f)
        out.append(e.model_for(t, role))
    return out


def test_escalate_after_defaults_and_overrides(cfg, cost_bias):
    assert cfg.models.escalate_after == 2
    e = make_engine(cfg, happy_agent)
    big = e.board.create("Big", complexity="large")
    assert _tiers(e, big, "programmer") == ["sonnet", "opus", "opus", "opus", "opus"]  # T-358: the last allowed attempt is one up
    small = e.board.create("Small", complexity="small")
    assert _tiers(e, small, "uiux") == ["haiku", "sonnet", "sonnet", "sonnet", "opus"]
    cfg.models.escalate_after = 1
    assert _tiers(e, small, "programmer") == ["haiku", "sonnet", "opus", "opus", "opus"]
    cfg.models.escalate = False
    assert _tiers(e, small, "programmer") == ["haiku"] * 5


def test_sensitive_floor_and_min_tier_with_slow_escalation(cfg):
    e = make_engine(cfg, happy_agent)
    s = e.board.create("Sens", complexity="small", risk="sensitive")
    assert _tiers(e, s, "programmer", 4) == ["sonnet", "opus", "opus", "opus"]
    k = e.board.create("Kept", complexity="small", min_tier="large")
    assert _tiers(e, k, "programmer", 2) == ["opus", "opus"]


# ------------------------------------------------- reviewer blocking_kind (T-081)
def _review_bounce(e, tid, **result):
    e._after_reviewer(e.board.get(tid), {"verdict": "changes_requested", **result}, None)
    return e.board.get(tid)


def test_docs_bounces_never_escalate_above_medium(cfg):
    cfg.limits.max_bounces = 20
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Small fix", complexity="small")
    for _ in range(6):
        t = _review_bounce(e, t.id, blocking_kind="docs")
    assert t.meta["bounces"] == 6 and t.meta["docs_bounces"] == 6
    assert e.model_for(t, "programmer") == "sonnet"


def test_code_bounces_escalate_and_missing_or_invalid_kind_is_code(cfg):
    cfg.limits.max_bounces = 20
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Small fix", complexity="small")
    t = _review_bounce(e, t.id)  # field missing
    assert e.model_for(t, "programmer") == "haiku"
    t = _review_bounce(e, t.id, blocking_kind="weird")
    assert "docs_bounces" not in t.meta or not t.meta["docs_bounces"]
    assert e.model_for(t, "programmer") == "sonnet"  # two code bounces: one tier
    t = _review_bounce(e, t.id, blocking_kind="code")
    t = _review_bounce(e, t.id, blocking_kind="code")
    assert e.model_for(t, "programmer") == "opus"


def test_docs_bounces_do_not_hide_code_bounces(cfg):
    cfg.limits.max_bounces = 20
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Small fix", complexity="small")
    for kind in ("docs", "docs", "code", "code"):
        t = _review_bounce(e, t.id, blocking_kind=kind)
    assert e.model_for(t, "programmer") == "sonnet"
    for _ in range(2):
        t = _review_bounce(e, t.id, blocking_kind="code")
    assert e.model_for(t, "programmer") == "opus"
