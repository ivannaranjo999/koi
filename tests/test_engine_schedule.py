"""Scheduling: touches, priorities, plan-ahead, resolver-first, turn caps."""


from koi import ops

from conftest import write_result
from engine_helpers import FixedBudget, _planned, happy_agent, make_engine, run_until_quiet


def _programmers(e):
    return [tid for role, tid in e.runner.started if role == "programmer"]


def _parallel_cfg(cfg, n=4):
    cfg.billing.max_parallel = n
    cfg.roles["programmer"].max_parallel = n


def test_overlapping_touches_run_in_parallel(cfg):
    _parallel_cfg(cfg)
    e = make_engine(cfg, happy_agent, FixedBudget(4))
    a = e.board.create("A", status="planned", role="programmer", touches=["src/*.py"])
    b = e.board.create("B", status="planned", role="programmer", touches=["src/a.py"])
    e.tick()
    assert set(_programmers(e)) == {a.id, b.id}


def test_max_same_file_caps_in_flight_tickets(cfg):
    _parallel_cfg(cfg)
    cfg.limits.max_same_file = 2
    cfg.git.auto_merge = True  # Merging holds the file too (T-389): off, the third waits until a person merges
    e = make_engine(cfg, happy_agent, FixedBudget(4))
    ts = [e.board.create(n, status="planned", role="programmer", touches=["src/a.py"]) for n in "ABC"]
    e.tick()
    assert set(_programmers(e)) == {ts[0].id, ts[1].id}
    for _ in range(40):
        e.tick()
        if ts[2].id in _programmers(e):
            break
    assert ts[2].id in _programmers(e)


def test_equal_priority_prefers_non_overlapping_but_priority_wins(cfg):
    _parallel_cfg(cfg)
    cfg.billing.max_parallel = 1
    e = make_engine(cfg, happy_agent, FixedBudget(1))
    h = e.board.create("H", status="in_progress", role="programmer", touches=["src/a.py"], branch="koi/h")
    a = e.board.create("A", status="planned", role="programmer", touches=["src/a.py"])
    b = e.board.create("B", status="planned", role="programmer", touches=["docs/x.md"])
    assert [t.id for t, _ in e.candidates() if t.id != h.id][0] == b.id
    e.board.update(a.id, priority=1)
    assert [t.id for t, _ in e.candidates() if t.id != h.id][0] == a.id


def test_bug_ticket_scheduled_before_priority_1_feature(cfg):
    _parallel_cfg(cfg)
    cfg.billing.max_parallel = 1
    e = make_engine(cfg, happy_agent, FixedBudget(1))
    feat = e.board.create("Feat", status="planned", role="programmer", priority=1)
    bug = e.board.create("Bug", status="planned", role="programmer", priority=3, kind="bug")
    assert [t.id for t, _ in e.candidates()][0] == bug.id


def test_bug_p5_scheduled_before_feature_p1(cfg):
    _parallel_cfg(cfg)
    cfg.billing.max_parallel = 1
    e = make_engine(cfg, happy_agent, FixedBudget(1))
    e.board.create("Feat", status="planned", role="programmer", priority=1)
    bug = e.board.create("Bug", status="planned", role="programmer", priority=5, kind="bug")
    assert [t.id for t, _ in e.candidates()][0] == bug.id


def test_union_file_touches_never_overlap(cfg):
    _parallel_cfg(cfg)
    cfg.limits.max_same_file = 1
    e = make_engine(cfg, happy_agent, FixedBudget(4))
    a = e.board.create("A", status="planned", role="programmer", touches=["CHANGELOG.md"])
    b = e.board.create("B", status="planned", role="programmer", touches=["CHANGELOG.md"])
    e.tick()
    assert set(_programmers(e)) == {a.id, b.id}


def test_shares_with_lists_in_flight_overlaps(cfg):
    e = make_engine(cfg, happy_agent)
    h = e.board.create("H", status="in_progress", role="programmer", touches=["src/a.py"], branch="koi/h")
    t = e.board.create("T", status="planned", role="programmer", touches=["src/*.py", "x.md"])
    assert ops.shares_with(cfg.repo, e.board.tickets(), t) == {h.id: ["src/*.py"]}
    assert ops.shares_lines(cfg.repo, e.board.tickets(), t) == [f"shares src/*.py with {h.id} (will merge)"]
    assert f"shares src/*.py with {h.id} (will merge)" in ops.show_text(cfg, e.board, e.store, t.id)


def test_plan_queue_priority_1_2_skips_plan_ahead():
    from types import SimpleNamespace as N
    def tk(i, p):
        return N(id=f"T-{i:03}", number=i, priority=p, status="backlog", meta={}, depends_on=[])
    ts = [tk(1, 3), tk(2, 3), tk(3, 2), tk(4, 1)]
    allowed, waiting = ops.plan_queue(ts, set(), 1)
    assert [t.id for t in allowed] == ["T-004", "T-003"]
    assert [t.id for t in waiting] == ["T-001", "T-002"]


def test_plan_queue_never_holds_a_ticket_back_with_answers():
    from types import SimpleNamespace as N
    ts = [N(id=f"T-{i:03}", number=i, priority=3, status="backlog", meta=m, depends_on=[])
          for i, m in ((1, {}), (2, {}), (3, {"questions": [{"id": "Q1"}]}))]
    allowed, waiting = ops.plan_queue(ts, set(), 1)
    assert [t.id for t in allowed + waiting] == ["T-001", "T-002"]  # T-003 is no fresh idea: not limited


def test_non_overlapping_and_untouched_tickets_run_in_parallel(cfg):
    cfg.billing.max_parallel = 3
    cfg.roles["programmer"].max_parallel = 3
    e = make_engine(cfg, happy_agent, FixedBudget(3))
    a = e.board.create("A", status="planned", role="programmer", touches=["src/a.py"])
    b = e.board.create("B", status="planned", role="programmer", touches=["docs/*.md"])
    c = e.board.create("C", status="planned", role="programmer")
    e.tick()
    assert set(_programmers(e)) == {a.id, b.id, c.id}


def test_touches_from_split_and_planner_result(cfg):
    def agent(role, spec):
        if role == "planner":
            out = spec.workdir / "out"
            if spec.ticket_id == "T-001":
                (out / "tickets").mkdir(parents=True, exist_ok=True)
                (out / "tickets" / "01-x.md").write_text("---\ntitle: X\ntouches: [src/x.py]\n---\n## Goal\n")
                write_result(spec, {"status": "success", "summary": "split"}, "split\n")
            else:
                write_result(spec, {"status": "success", "touches": ["a/*.py", " "], "summary": "plan"}, "plan\n")
    e = make_engine(cfg, agent)
    e.board.create("Big")
    e.tick(); e.tick()
    assert e.board.get("T-002").touches == ["src/x.py"]
    e.board.create("Small")
    e.tick(); e.tick()
    assert e.board.get("T-003").touches == ["a/*.py"]


# ------------------------------------------------------- just-in-time planning
def _plan_only(cfg, n=8, plan_ahead=1):
    cfg.limits.plan_ahead = plan_ahead
    cfg.roles["programmer"].max_parallel = 0  # keep planned tickets planned
    e = make_engine(cfg, happy_agent)
    for i in range(n):
        e.board.create(f"Idea {i}", status="backlog", priority=3 if i != 5 else 1)
    return e


def _planners(e):
    return [tid for role, tid in e.runner.started if role == "planner"]


def test_plan_ahead_one_plans_a_single_ticket_until_it_starts(cfg):
    e = _plan_only(cfg)
    run_until_quiet(e, 5)
    assert _planners(e) == ["T-006"]  # priority 1 first
    assert e.board.get("T-006").status == "planned"
    e.board.update("T-006", status="in_progress")  # a programmer started on it
    run_until_quiet(e, 3)
    assert _planners(e) == ["T-006", "T-001"]  # then by age
    run_until_quiet(e, 3)
    assert len(_planners(e)) == 2


def test_plan_ahead_three_and_split_children_take_slots(cfg):
    e = _plan_only(cfg, plan_ahead=3)
    run_until_quiet(e, 5)
    assert _planners(e) == ["T-006", "T-001", "T-002"]


def test_planned_split_child_holds_a_slot(cfg):
    e = _plan_only(cfg, n=3, plan_ahead=2)
    e.board.create("Child", status="planned", role="programmer", parent="T-001")
    run_until_quiet(e, 3)
    assert len(_planners(e)) == 1


def test_replans_are_not_limited(cfg):
    e = _plan_only(cfg, n=2)
    run_until_quiet(e, 3)
    assert _planners(e) == ["T-001"]
    e.board.create("Stuck", status="backlog", replans=1)
    run_until_quiet(e, 3)
    assert "T-003" in _planners(e) and "T-002" not in _planners(e)


def test_status_marks_tickets_waiting_to_be_planned(cfg):
    from koi import ops
    e = _plan_only(cfg, n=3)
    run_until_quiet(e, 3)
    text = ops.status_text(cfg, e.store, e.board, True)
    assert text.count("waiting to be planned") == 2
    assert "T-001" in text and "T-001 [Ready]" in text


def test_priority_before_stage_for_non_bug_tickets(cfg):
    _parallel_cfg(cfg)
    cfg.billing.max_parallel = 1
    e = make_engine(cfg, happy_agent, FixedBudget(1))
    e.board.create("Testing p4", status="testing", role="tester", priority=4, branch="koi/t")
    ready = e.board.create("Ready p1", status="planned", role="programmer", priority=1)
    assert [t.id for t, _ in e.candidates()][0] == ready.id


def test_same_priority_closer_to_done_first(cfg):
    _parallel_cfg(cfg)
    e = make_engine(cfg, happy_agent, FixedBudget(4))
    early = e.board.create("Early", status="in_progress", role="programmer", priority=3, branch="koi/e")
    mid = e.board.create("Mid", status="review", role="reviewer", priority=3, branch="koi/m")
    late = e.board.create("Late", status="testing", role="tester", priority=3, branch="koi/l")
    order = [t.id for t, _ in e.candidates()]
    assert order.index(late.id) < order.index(mid.id) < order.index(early.id)


def test_same_priority_testing_before_planned(cfg):
    _parallel_cfg(cfg)
    cfg.billing.max_parallel = 1
    e = make_engine(cfg, happy_agent, FixedBudget(1))
    e.board.create("Ready", status="planned", role="programmer", priority=2)
    testing = e.board.create("Testing", status="testing", role="tester", priority=2, branch="koi/t")
    assert [t.id for t, _ in e.candidates()][0] == testing.id


def test_backlog_and_planned_stay_priority_ordered(cfg):
    _parallel_cfg(cfg)
    cfg.roles["planner"].max_parallel = 4
    cfg.limits.plan_ahead = 5  # the planned ticket must not keep the priority-3 idea waiting
    e = make_engine(cfg, happy_agent, FixedBudget(4))
    p3 = e.board.create("P3", status="backlog", role="planner", priority=3)
    p1 = e.board.create("P1", status="backlog", role="planner", priority=1)
    planned = e.board.create("Planned", status="planned", role="programmer", priority=2)
    order = [t.id for t, _ in e.candidates()]
    # planned has no advantage over backlog: pure priority order (p1, planned p2, p3)
    assert order == [p1.id, planned.id, p3.id]


def test_candidates_do_not_crash_on_unknown_status(cfg):
    _parallel_cfg(cfg)
    e = make_engine(cfg, happy_agent, FixedBudget(4))
    e.board.create("Odd", status="needs_human", role="programmer", priority=1)
    plain = e.board.create("Plain", status="planned", role="programmer", priority=2)
    assert plain.id in [t.id for t, _ in e.candidates()]


def _finish_first_setup(cfg):
    cfg.git.auto_merge = True
    cfg.limits.conflict_resolver = True
    cfg.billing.max_parallel = 1
    e = make_engine(cfg, happy_agent, FixedBudget(1))
    m = e.board.create("Merging one", status="ready_to_merge", role="programmer", branch="koi/m")
    new = e.board.create("New build", status="planned", role="programmer", priority=1)
    e._parked_merge[m.id] = {"why": "no free slot"}
    return e, m, new


def test_finish_first_resolver_starts_before_higher_priority_build(cfg):
    e, m, new = _finish_first_setup(cfg)
    merged = []
    e.merge = lambda t: (merged.append(t.id), e._unpark_merge(t.id))
    e.schedule()
    assert merged == [m.id]


def test_finish_first_reserves_slot_while_resolver_waits(cfg):
    e, m, new = _finish_first_setup(cfg)
    e._resolver_blocker = lambda active=None: "no free resolver slot"
    e.merge = lambda t: None
    tried = []
    e.try_start = lambda t, role: tried.append(t.id) or True
    e.schedule()
    assert tried == [] and e.store.get("resolver_reserved") == m.id
    cfg.billing.max_parallel = 2  # a second slot is free for others
    e.budget.allowed = 2
    e.schedule()
    assert tried == [new.id]


def test_max_merging_blocks_new_builds_but_not_planning(cfg):
    cfg.billing.max_parallel = 3
    cfg.limits.max_merging = 1
    cfg.limits.plan_ahead = 10
    e = make_engine(cfg, happy_agent, FixedBudget(3))
    for n in range(2):
        e.board.create(f"M{n}", status="ready_to_merge", role="programmer", branch=f"koi/m{n}")
    build = e.board.create("Build", status="planned", role="programmer")
    idea = e.board.create("Idea", status="backlog", role="planner")
    ids = [t.id for t, _ in e.candidates()]
    assert build.id not in ids and idea.id in ids
    cfg.limits.max_merging = 2
    assert build.id in [t.id for t, _ in e.candidates()]


def test_paused_gate_starts_nothing_then_resolver_first(cfg):
    e, m, new = _finish_first_setup(cfg)
    merged = []
    e.merge = lambda t: (merged.append(t.id), e._unpark_merge(t.id))
    e.store.set("paused", "1")
    e.schedule()
    assert merged == []
    e.store.set("paused", None)
    e.schedule()
    assert merged == [m.id]


def _cap_engine(cfg, seen):
    def script(role, spec):
        seen.append(spec.max_turns)
        happy_agent(role, spec)
    return make_engine(cfg, script)


def _started_event(e):
    return " | ".join(" ".join(str(x) for x in tuple(ev)) for ev in e.store.events() if "turns" in " ".join(str(x) for x in tuple(ev)))


def test_start_run_turn_cap_learned_stage_and_fixed(cfg):
    import dataclasses

    # no history: floor x complexity factor, shown in the run_started event
    seen = []
    e = _cap_engine(cfg, seen)
    base = cfg.roles["programmer"].max_turns
    _planned(e)
    e.tick()
    assert seen[-1] >= base and seen[-1] <= 3 * base
    assert f"{seen[-1]} turns" in str(_started_event(e))

    # an explicit stage max_turns wins verbatim
    seen = []
    e = _cap_engine(cfg, seen)
    orig = e._stage
    e._stage = lambda t, role=None: dataclasses.replace(orig(t, role), max_turns=7)
    _planned(e)
    e.tick()
    assert seen[-1] == 7 and "stage max_turns" in str(_started_event(e))


def test_start_run_learn_turns_false_uses_role_cap(cfg):
    seen = []
    cfg.limits.learn_turns = False
    e = _cap_engine(cfg, seen)
    _planned(e)
    e.tick()
    assert seen == [cfg.roles["programmer"].max_turns]
    assert "fixed role cap" in str(_started_event(e))
