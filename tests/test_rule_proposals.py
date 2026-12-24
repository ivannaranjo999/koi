"""House rules that agents propose (T-472): checks, the store, runs, `koi todo`, the dashboard."""
import json

import pytest

from koi import house_rules, needs, ops, prompts, rule_proposals
from koi.store import Store
from conftest import write_result
from engine_helpers import happy_agent, make_engine, run_until_quiet
from test_needs import cfg7, koi  # noqa: F401  (fixture)
from test_supervisor_web import call, home, web  # noqa: F401  (fixtures)

ONE = {"name": "one-text", "text": "One function builds each text.", "why": "a.py and b.py differ"}


def rule(name, **kw):
    return {**ONE, "name": name, **kw}


def test_malformed_and_surplus_proposals_are_dropped():
    bad = [None, "x", 3, {}, {"name": "a"}, rule("Bad Name"), rule("a" * 41), rule("a", text=""), rule("a", text="x" * 301),
           rule("a", text="two\nlines"), rule("a", text="esc \x1b[2J"), rule("a", why="\x1b[2J"), rule(["a"]), rule("a", text=5)]
    assert rule_proposals.normalize(bad) == []
    for raw in (None, "a", 5, ONE):
        assert rule_proposals.normalize(raw) == []
    good = rule_proposals.normalize([*bad, rule("a", why=None), rule("a", text="Again."), rule("b"), rule("c"), rule("d")])
    assert [p["id"] for p in good] == ["a", "b", "c"]
    assert good[0] == {"id": "a", "text": ONE["text"], "why": ""}


def test_a_known_name_is_not_stored_again(cfg, tmp_path):
    store = Store(tmp_path / "s.db")
    house_rules.add(cfg, "old", "Old.")
    record = lambda *names: [p["id"] for p in rule_proposals.record(cfg, store, "T-1", "reviewer", [rule(n) for n in names])]
    assert record("old", "a", "b") == ["a", "b"]
    assert record("a", "b", "c") == ["c"]
    rule_proposals.dismiss(store, "a")
    rule_proposals.accept(cfg, store, "b")
    house_rules.remove(cfg, "b")  # the person's decision counts, also when they change their mind
    assert record("a", "b") == [] and [p["id"] for p in rule_proposals.open_items(store)] == ["c"]
    house_rules.add(cfg, "c", "By hand.")
    assert rule_proposals.todo_rows(cfg, store) == []


def test_prefix_read_takes_the_underscore_literally(tmp_path):
    store = Store(tmp_path / "s.db")
    store.set("ruleXproposal:x", "1")
    store.set("rule_proposal:y", "2")
    assert store.state_prefix("rule_proposal:") == {"rule_proposal:y": "2"}
    store.set("rule_proposal:z", "not json")
    assert rule_proposals.open_items(store) == []


def test_a_run_gives_one_row_and_one_notification(cfg):
    def agent(role, spec):
        happy_agent(role, spec)
        if role in ("programmer", "tester"):  # the tester proposes the same again
            path = spec.workdir / "out" / "result.json"
            path.write_text(json.dumps({**json.loads(path.read_text()), "house_rules_proposed": [ONE, {"name": 1}]}))
    e = make_engine(cfg, agent)
    sent = []
    e.notify = lambda message, ticket_id=None, kind="notice", push=True: sent.append((kind, ticket_id, message))
    t = e.board.create("Job")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "ready_to_merge"
    [n] = needs.items(cfg, e.store, e.board.tickets())
    assert (n.kind, n.ticket, n.id, n.waits, n.command) == ("rule", "RULES", "one-text", False, "koi todo apply RULES one-text")
    [(_, tid, text)] = [x for x in sent if x[0] == "human_action"]
    assert tid == t.id and ONE["text"] in text and "koi todo done RULES one-text" in text
    assert house_rules.load(cfg) == ([], [])


def test_an_error_never_fails_the_run(cfg, monkeypatch):
    def boom(*a):
        raise OSError("disk full")
    monkeypatch.setattr(rule_proposals, "record", boom)
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Job")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "ready_to_merge"
    assert any(x["kind"] == "house_rules_error" and "disk full" in x["message"] for x in e.store.events(200))


@pytest.mark.parametrize("held", [False, True])
def test_every_way_a_run_ends_with_a_result_records(cfg, held):
    """A failed run, and a run whose ticket a person closed meanwhile."""
    def agent(role, spec):
        write_result(spec, {"status": "failed", "summary": "no", "house_rules_proposed": [ONE]})
        if held:
            ops.set_status(e.board, t.id, "done", "closed")
    e = make_engine(cfg, agent)
    t = e.board.create("Job", status="planned", role="programmer")
    run_until_quiet(e, 2)
    assert [p["id"] for p in rule_proposals.open_items(e.store)] == ["one-text"]


@pytest.fixture
def proposed(cfg7):  # noqa: F811
    cfg, store, board, url = cfg7
    rule_proposals.record(cfg, store, "T-9", "reviewer", [ONE, rule("other", text="Other text.")])
    return cfg, store, board, url


def test_todo_shows_accepts_and_dismisses(proposed, capsys, monkeypatch):
    cfg, store, board, _ = proposed
    assert koi("todo") == 0
    out = capsys.readouterr()
    assert "RULES" in out.out and "one-text" in out.out and "koi todo apply RULES NAME accepts" in out.err
    assert koi("todo", "-v") == koi("status") == 0
    out = capsys.readouterr().out
    assert "a.py and b.py differ (proposed by reviewer on T-9)" in out and "koi todo apply RULES one-text" in out
    assert "RULES one-text [blocks nothing: no ticket waits for it] new house rule?" in ops.status_text(cfg, store, board, False)
    assert koi("todo", "show", "RULES", "one-text") == 0
    assert ONE["text"] in capsys.readouterr().out
    monkeypatch.setattr("koi.prompt.confirm", lambda *a: False)
    assert koi("todo", "apply", "RULES", "one-text") == 1 and house_rules.load(cfg)[0] == []
    assert koi("todo", "apply", "rules", "One-Text", "--yes") == 0
    assert koi("todo", "apply", "RULES", "one-text", "--yes") == 1
    capsys.readouterr()
    assert koi("rule", "ls") == 0 and ONE["text"] in capsys.readouterr().out
    assert koi("todo", "done", "RULES", "other") == 0 and koi("todo", "done", "RULES", "other") == 1
    assert koi("todo", "done", "RULES", "nope") == 1
    with pytest.raises(SystemExit):
        koi("todo", "done", "RULES")
    assert needs.items(cfg, store, board.tickets()) == [] and [r.name for r in house_rules.load(cfg)[0]] == ["one-text"]


def test_a_full_list_keeps_the_proposal_open(proposed, capsys):
    cfg, store, *_ = proposed
    for i in range(house_rules.MAX_RULES):
        house_rules.add(cfg, f"r{i}", "x")
    assert koi("todo", "apply", "RULES", "one-text", "--yes") == 1
    assert "at most 20 rules" in capsys.readouterr().err
    assert len(rule_proposals.open_items(store)) == 2


def test_the_dashboard_lists_accepts_and_dismisses(proposed):
    cfg, _, _, url = proposed
    get = lambda path: json.loads(call(url + path)[1])
    rows = get("/api/actions")["actions"]
    assert [(r["kind"], r["ticket"], r["id"]) for r in rows] == [("rule", "RULES", "one-text"), ("rule", "RULES", "other")]
    assert get("/api/overview")["projects"][0]["needs_you"] == 2
    assert call(url + "/api/actions/RULES/one-text/apply", {"project": "webby"})[0] == 200
    assert call(url + "/api/actions/RULES/other/resolve", {"project": "webby"})[0] == 200
    assert call(url + "/api/actions/RULES/other/resolve", {"project": "webby"})[0] == 404
    assert get("/api/actions")["actions"] == [] and [r.name for r in house_rules.load(cfg)[0]] == ["one-text"]


def test_the_dashboard_script_draws_rules_as_text_only():
    from koi.web import assets
    assert "ruleneed.js" in assets.JS_PARTS and "innerHTML" not in (assets.JS_DIR / "ruleneed.js").read_text()


def test_agents_are_told_the_format():
    assert '"house_rules_proposed": [{"name"' in prompts.builtin_text("_common")
