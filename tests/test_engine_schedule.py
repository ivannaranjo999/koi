"""Scheduling: touches, priorities, plan-ahead, resolver-first, turn caps."""


from koi import fixed_values, same_files

from conftest import write_result
from engine_helpers import FixedBudget, _planned, happy_agent, make_engine, run_until_quiet
from workflows import own_planner
from screens import show


def _builders(e):
    return [tid for role, tid in e.runner.started if role == "builder"]


def _parallel_cfg(cfg, n=4):
    cfg.billing.max_parallel = n
    cfg.roles["builder"].max_parallel = n


def test_overlapping_touches_run_in_parallel(cfg):
    _parallel_cfg(cfg)
    e = make_engine(cfg, happy_agent, FixedBudget(4))
    a = e.board.create("A", status="planned", role="programmer", touches=["src/*.py"])
    b = e.board.create("B", status="planned", role="programmer", touches=["src/a.py"])
    e.tick()
    assert set(_builders(e)) == {a.id, b.id}


def test_max_same_file_caps_in_flight_tickets(cfg):
    _parallel_cfg(cfg)
    cfg.limits.max_same_file = 2
    cfg.git.auto_merge = True  # Merging holds the file too (T-389): off, the third waits until a person merges
    e = make_engine(cfg, happy_agent, FixedBudget(4))
    ts = [e.board.create(n, status="planned", role="programmer", touches=["src/a.py"]) for n in "ABC"]
    e.tick()
    assert set(_builders(e)) == {ts[0].id, ts[1].id}
    for _ in range(40):
        e.tick()
        if ts[2].id in _builders(e):
            break
    assert ts[2].id in _builders(e)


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
    assert set(_builders(e)) == {a.id, b.id}


def test_shares_with_lists_in_flight_overlaps(cfg):
    e = make_engine(cfg, happy_agent)
    h = e.board.create("H", status="in_progress", role="programmer", touches=["src/a.py"], branch="koi/h")
    t = e.board.create("T", status="planned", role="programmer", touches=["src/*.py", "x.md"])
    assert same_files.shares_with(cfg.repo, e.board.tickets(), t) == {h.id: ["src/*.py"]}
    assert same_files.shares_with(cfg.repo, e.board.tickets(), t) == {h.id: ["src/*.py"]}
    assert h.id in show(cfg, e.board, e.store, t.id)


def test_non_overlapping_and_untouched_tickets_run_in_parallel(cfg):
    cfg.billing.max_parallel = 3
    cfg.roles["builder"].max_parallel = 3
    e = make_engine(cfg, happy_agent, FixedBudget(3))
    a = e.board.create("A", status="planned", role="programmer", touches=["src/a.py"])
    b = e.board.create("B", status="planned", role="programmer", touches=["docs/*.md"])
    c = e.board.create("C", status="planned", role="programmer")
    e.tick()
    assert set(_builders(e)) == {a.id, b.id, c.id}


def test_touches_from_split_and_builder_result(cfg):
    def agent(role, spec):
        if role == "builder":
            out = spec.workdir / "out"
            if spec.ticket_id == "T-1":
                (out / "tickets").mkdir(parents=True, exist_ok=True)
                (out / "tickets" / "01-x.md").write_text("---\ntitle: X\ntouches: [src/x.py]\n---\n## Goal\n")
                write_result(spec, {"status": "success", "summary": "split"}, "split\n")
            else:
                write_result(spec, {"status": "success", "touches": ["a/*.py", " "], "summary": "plan"}, "plan\n")
    e = make_engine(cfg, agent)
    e.board.create("Big")
    e.tick(); e.tick()
    assert e.board.get("T-2").touches == ["src/x.py"]
    e.board.create("Small")
    e.tick(); e.tick()
    assert e.board.get("T-3").touches == ["a/*.py"]


# ------------------------------------------------------- a planning stage of your own
def test_an_own_planner_plans_every_idea_in_priority_order(cfg):
    """No cap on how much is planned ahead: only the role limit holds an idea."""
    own_planner(cfg)
    cfg.roles["builder"].max_parallel = 0  # keep planned tickets planned
    e = make_engine(cfg, happy_agent)
    ideas = [e.board.create(f"Idea {p}", priority=p) for p in (3, 4, 1)]
    run_until_quiet(e, 8)
    assert [tid for role, tid in e.runner.started if role == "planner"] == ["T-3", "T-1", "T-2"]
    assert {e.board.get(t.id).status for t in ideas} == {"planned"}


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
    early = e.board.create("Early", status="planned", role="programmer", priority=3)
    mid = e.board.create("Mid", status="in_progress", role="programmer", priority=3, branch="koi/m")
    late = e.board.create("Late", status="review", role="reviewer", priority=3, branch="koi/l")
    order = [t.id for t, _ in e.candidates()]
    assert order.index(late.id) < order.index(mid.id) < order.index(early.id)


def test_same_priority_review_before_planned(cfg):
    _parallel_cfg(cfg)
    cfg.billing.max_parallel = 1
    e = make_engine(cfg, happy_agent, FixedBudget(1))
    e.board.create("Ready", status="planned", role="programmer", priority=2)
    review = e.board.create("Review", status="review", role="reviewer", priority=2, branch="koi/t")
    assert [t.id for t, _ in e.candidates()][0] == review.id


def test_backlog_and_planned_stay_priority_ordered(cfg):
    _parallel_cfg(cfg)
    e = make_engine(cfg, happy_agent, FixedBudget(4))
    p3 = e.board.create("P3", status="backlog", priority=3)
    p1 = e.board.create("P1", status="backlog", priority=1)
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


def test_max_merging_blocks_new_builds_but_not_planning(cfg, monkeypatch):
    own_planner(cfg)
    cfg.billing.max_parallel = 3
    monkeypatch.setattr(fixed_values, "MAX_MERGING", 1)
    e = make_engine(cfg, happy_agent, FixedBudget(3))
    for n in range(2):
        e.board.create(f"M{n}", status="ready_to_merge", role="programmer", branch=f"koi/m{n}")
    build = e.board.create("Build", status="planned", role="programmer")
    idea = e.board.create("Idea", status="backlog", role="planner")
    ids = [t.id for t, _ in e.candidates()]
    assert build.id not in ids and idea.id in ids
    monkeypatch.setattr(fixed_values, "MAX_MERGING", 2)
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
    base = cfg.roles["builder"].max_turns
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
    assert seen == [cfg.roles["builder"].max_turns]
    assert "fixed role cap" in str(_started_event(e))
