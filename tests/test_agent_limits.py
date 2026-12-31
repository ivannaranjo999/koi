"""T-623: no limit per role. `billing.max_parallel` and `max_agents_total` limit the agents, and only the conflict
resolver runs one at a time."""

from koi import fixed_values, queue, speed

from engine_helpers import FixedBudget, happy_agent, make_engine


def _engine(cfg, slots=5):
    cfg.billing.max_parallel = slots
    return make_engine(cfg, happy_agent, FixedBudget(slots))


def _planned(e, n=5, **meta):
    return [e.board.create(f"T{i}", status="planned", role="programmer", **meta) for i in range(n)]


def _running(e):
    return [r["role"] for r in e.store.active_runs()]


def test_five_free_tickets_get_five_builders(cfg):
    e = _engine(cfg)
    for i in range(5):
        e.board.create(f"T{i}", status="planned", role="programmer", touches=[f"src/f{i}.py"])
    e.tick()
    assert _running(e) == ["builder"] * 5


def test_the_total_of_all_projects_still_holds(cfg):
    e = _engine(cfg)
    e._solo_supervisor().gcfg.max_agents_total = 3  # solo() never reads ~/.koi
    _planned(e)
    e.tick()
    assert _running(e) == ["builder"] * 3


def test_the_same_file_cap_still_holds(cfg):
    cfg.limits.max_same_file = 2
    e = _engine(cfg)
    _planned(e, touches=["src/a.py"])
    e.tick()
    assert _running(e) == ["builder"] * 2


def test_only_one_resolver_at_a_time(cfg):
    e = _engine(cfg)
    assert e._resolver_blocker() is None
    e.store.add_run("T-9", "resolver", "opus")
    assert e._resolver_blocker() == "no free resolver slot"


def test_one_place_is_reserved_for_waiting_resolvers(cfg, monkeypatch):
    cfg.git.auto_merge = True
    e = _engine(cfg)
    e.merge = lambda t: None
    e._resolver_blocker = lambda active=None: "no free slot or budget"
    first, second = (e.board.create(n, status="ready_to_merge", role="programmer", branch=f"koi/{n}") for n in "ab")
    e._parked_merge.update({first.id: {"why": "x"}, second.id: {"why": "x"}})
    assert e._finish_first() == [first.id]
    monkeypatch.setattr(fixed_values, "MAX_RESOLVERS", 2)
    assert e._finish_first() == [first.id, second.id]


def test_what_an_older_koi_saved_about_a_role_limit_still_shows():
    data = {"used": 1, "limit": 1, "role": "builder", "setting": "roles.builder.max_parallel"}
    reason = {"code": "role_limit", "title": "Role limit reached", "text": "builder limit: 1/1 running", "data": data}
    snap = {"waiting": [{"code": "role_limit", "word": "role limit", "entries": [{"id": "T-2", "reasons": [reason]}]}],
            "running": [], "next": [], "stages": [], "merge_queue": [], "release": [],
            "now": {"agents_used": 1, "agents_max": 2, "limit": reason}}
    assert "T-2" in queue.render_text(snap)
    held = [{"code": "role_limit", "role": "builder", "used": 1, "limit": 1, "count": 1,
             "setting": "roles.builder.max_parallel", "text": "builder limit: 1/1 running"}]
    assert speed.speed_info(None, 1, 2, held=held)["text"]
