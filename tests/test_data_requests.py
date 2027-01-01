"""Data paths a person decides on once: koi's proposal, requests by agents, the daily notice, the engine hook."""
import time

import pytest

from koi import data_requests as dr
from koi import paths, settings
from koi.datadetect import Candidate
from koi.store import Store

from conftest import write_result
from engine_helpers import happy_agent, make_engine

DAY, NEXT = "2026-12-23", "2026-12-24"


@pytest.fixture
def pcfg(cfg):
    """A project whose config file exists, with data in and outside the repo."""
    f = paths.project_config(cfg.name)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(f"project:\n  repo: {cfg.repo}\n")
    (cfg.repo / "data").mkdir()
    (cfg.repo / "data/a.csv").write_text("1")
    (cfg.repo.parent / "photos").mkdir()
    (cfg.repo.parent / "photos/p.png").write_text("22")
    return cfg


@pytest.fixture
def store(pcfg):
    return Store(pcfg.db_path)


def propose(cfg, store, *names):
    return dr.save_proposal(cfg, store, [Candidate(n, "folder", 1, "x.py:1") for n in names])


def ask(cfg, store, *raw, ticket="T-1", day=DAY):
    found = dr.measure(cfg.repo, dr.wanted(cfg, dr.load(store), list(raw)))
    return dr.add_requests(cfg, store, ticket, "programmer", found, day)


def ids(cfg, store):
    return [i["id"] for i in dr.items(cfg, dr.load(store))]


def saved(cfg):
    return settings.get("project", cfg.name, "runner.mounts")["value"]


def test_one_proposal_that_stays_as_shown(pcfg, store):
    assert propose(pcfg, store, "data") and not propose(pcfg, store, "other")
    assert ids(pcfg, store) == ["A1"]
    assert [p["path"] for p in dr.load(store)["proposal"]] == ["data"]


def test_nothing_found_means_no_item(pcfg, store):
    assert not propose(pcfg, store)
    assert ids(pcfg, store) == []


def test_no_proposal_when_decided_in_config(pcfg, store):
    pcfg.runner.mounts = []
    assert not dr.needs_proposal(pcfg, dr.load(store)) and not propose(pcfg, store, "data")


def test_allow_proposal_writes_config_and_remembers_the_rest(pcfg, store):
    propose(pcfg, store, "data", str(pcfg.repo.parent / "photos"))
    assert dr.allow(pcfg, store, "a1", ["data"]) == ["data"]
    assert saved(pcfg) == ["data"] and ids(pcfg, store) == []
    assert ask(pcfg, store, {"path": str(pcfg.repo.parent / "photos")}) == []  # left out = answered
    pcfg.runner.mounts = None  # even when the setting is removed later
    assert not dr.needs_proposal(pcfg, dr.load(store))


def test_dismissed_proposal_is_never_asked_again(pcfg, store):
    propose(pcfg, store, "data")
    dr.skip(pcfg, store, "A1")
    assert ids(pcfg, store) == [] and not propose(pcfg, store, "data")
    assert ask(pcfg, store, {"path": "data"}) == []


def test_same_path_is_one_item(pcfg, store):
    (pcfg.repo.parent / "link").symlink_to(pcfg.repo / "data")
    same = [{"path": "data", "why": "x"}, {"path": str(pcfg.repo / "data")}, "./data/", {"path": str(pcfg.repo.parent / "link")}]
    assert ask(pcfg, store, *same) == ["R1"]
    assert ask(pcfg, store, *same, ticket="T-2") == []
    assert ids(pcfg, store) == ["R1"]


def test_skipped_request_is_never_asked_again(pcfg, store):
    ask(pcfg, store, {"path": "data"})
    dr.skip(pcfg, store, "R1")
    assert ask(pcfg, store, {"path": "data"}) == [] and ids(pcfg, store) == []


def test_secret_missing_and_mounted_paths_are_not_listed(pcfg, store):
    (pcfg.repo.parent / "s").mkdir()
    (pcfg.repo.parent / "s/.env").write_text("K=1")
    pcfg.runner.mounts = [{"path": "data", "mode": "ro"}]
    assert ask(pcfg, store, "~/.ssh", str(pcfg.repo.parent / "s"), "nope.db", "data", "data/a.csv", ".", "..",
               str(paths.home())) == []


@pytest.mark.parametrize("raw", [None, 3, "data", {"path": "data"}, [None, 1, [], {}, {"path": 5}, {"path": ""},
                                 {"path": "a\nb"}, {"path": "\x00"}, {"path": "~nobody-here/x"}, {"path": "x" * 9999}]])
def test_malformed_requests(pcfg, store, raw):
    assert dr.wanted(pcfg, dr.load(store), raw) == []


def test_why_is_made_safe_and_requests_are_capped(pcfg, store):
    for n in range(12):
        (pcfg.repo / f"d{n}").mkdir()
    assert len(ask(pcfg, store, *[{"path": f"d{n}", "why": "a\n\x1b[31mb" + "c" * 999} for n in range(12)])) == dr.MAX_PER_RUN
    why = dr.load(store)["requests"][0]["why"]
    assert why.startswith("a [31mb") and len(why) == dr.MAX_WHY


def test_allow_request_keeps_existing_entries(pcfg, store):
    old = {"path": str(pcfg.repo.parent / "photos"), "mode": "ro"}
    settings.set_value("project", pcfg.name, "runner.mounts", [old])
    pcfg.runner.mounts = [old]
    ask(pcfg, store, {"path": "data"})
    dr.allow(pcfg, store, "R1")
    assert saved(pcfg) == [old, "data"] and ids(pcfg, store) == []


def test_allowing_a_request_leaves_the_proposal_open(pcfg, store):
    propose(pcfg, store, "data")
    ask(pcfg, store, {"path": str(pcfg.repo.parent / "photos")})
    assert ids(pcfg, store) == ["A1", "R1"]
    dr.allow(pcfg, store, "R1")
    assert ids(pcfg, store) == ["A1"]
    dr.allow(pcfg, store, "A1")
    assert saved(pcfg) == [str(pcfg.repo.parent / "photos"), "data"] and ids(pcfg, store) == []


def test_allow_refuses_unknown_and_newly_secret_paths(pcfg, store):
    propose(pcfg, store, "data")
    with pytest.raises(ValueError, match="not in A1"):
        dr.allow(pcfg, store, "A1", ["/etc"])
    with pytest.raises(KeyError):
        dr.allow(pcfg, store, "R9")
    (pcfg.repo / "data/.env").write_text("K=1")
    with pytest.raises(ValueError, match="refused"):
        dr.allow(pcfg, store, "A1")
    assert saved(pcfg) is None and ids(pcfg, store) == ["A1"]


def test_failed_config_write_changes_nothing(pcfg, store, monkeypatch):
    propose(pcfg, store, "data")

    def fail(*a):
        raise ValueError("bad yaml")

    monkeypatch.setattr(settings, "set_value", fail)
    with pytest.raises(ValueError):
        dr.allow(pcfg, store, "A1")
    assert ids(pcfg, store) == ["A1"] and not store.db.in_transaction


def test_notice_is_grouped_and_once_a_day(pcfg, store):
    for n in ("d1", "d2", "d3"):
        (pcfg.repo / n).mkdir()
    ask(pcfg, store, "d1", "d2")
    text = dr.take_notice(pcfg, store, DAY)
    assert "R1" in text and "R2" in text
    ask(pcfg, store, "d3")
    assert dr.take_notice(pcfg, store, DAY) is None
    text = dr.take_notice(pcfg, store, NEXT)
    assert "R3" in text and "R1" not in text
    assert dr.take_notice(pcfg, store, "2026-12-25") is None


def test_broken_state_is_treated_as_empty(pcfg, store):
    for raw in ("{", "[]", '{"requests": [1], "skipped": null}'):
        store.set(dr.KEY, raw)
        assert dr.items(pcfg, dr.load(store)) == []


# ------------------------------------------------------------------ engine
def drain(e, day):
    """Let the data worker finish, then one tick to store and tell."""
    end = time.monotonic() + 10
    while e._data_pool and e._data_pool.running() and time.monotonic() < end:
        time.sleep(0.005)
    e.data_tick(day)


def notices(e):
    return [x["message"] for x in e.store.events_of_kind("notice") if "data for agents" in x["message"]]


def test_engine_proposes_once_and_tells_once(pcfg):
    e = make_engine(pcfg, happy_agent)
    e.data_tick(DAY)
    drain(e, DAY)
    drain(e, NEXT)
    drain(e, "2026-12-25")
    assert ids(pcfg, e.store) == ["A1"] and len(notices(e)) == 1


def test_engine_keeps_ticking_when_detection_fails(pcfg, monkeypatch):
    def fail(repo):
        raise OSError("disk")

    monkeypatch.setattr(dr.datadetect, "detect", fail)
    e = make_engine(pcfg, happy_agent)
    e.data_tick(DAY)
    drain(e, DAY)
    assert "OSError" in e.store.events_of_kind("data_request_error")[0]["message"]


def test_one_failing_result_does_not_drop_the_others(pcfg, monkeypatch):
    def fail(*a):
        raise OSError("disk")

    monkeypatch.setattr(dr, "save_proposal", fail)
    e = make_engine(pcfg, happy_agent)
    e.data_tick(DAY)
    e._record_data_paths(1, "T-1", "builder", {"data_paths": [{"path": "data", "why": "real rows"}]})
    drain(e, DAY)
    assert ids(pcfg, e.store) == ["R1"]
    assert "proposal failed: OSError" in e.store.events_of_kind("data_request_error")[0]["message"]


@pytest.mark.parametrize("raw, want", [([{"path": "data", "why": "real rows"}], ["R1"]), ("junk", []), ([{"path": 3}, 7], [])])
def test_engine_records_a_runs_data_paths_without_blocking(pcfg, raw, want):
    pcfg.runner.mounts = []

    def script(role, spec):
        happy_agent(role, spec)
        write_result(spec, {"status": "success", "summary": "built", "data_paths": raw})

    e = make_engine(pcfg, script)
    t = e.board.create("Job")
    e.schedule()
    e.check_runs()
    assert e.board.get(t.id).status == "review"  # the ticket went on
    drain(e, DAY)
    assert ids(pcfg, e.store) == want
    assert not e.store.events_of_kind("data_request_error")


def test_a_picked_list_makes_no_new_path_writable(pcfg, store):
    rw = [{"path": "../photos", "mode": "rw"}]
    with pytest.raises(ValueError, match="only the project's own config file can make a path writable"):
        dr.choose(pcfg, store, rw)
    pcfg.runner.mounts = rw  # the person wrote it in the file: it may stay
    assert dr.choose(pcfg, store, rw) == rw
