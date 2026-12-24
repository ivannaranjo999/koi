"""One list of what waits for a person (T-499): every reason a ticket is in `needs_human` shows in `koi todo`, `koi
status`, the digest, Telegram and the dashboard, with a command that ends the wait."""
import json
import re
import shlex

import pytest

from koi import cli, config, digest, gates, needs, ops, questions
from koi.board import Board
from koi.store import Store
from engine_helpers import make_engine, run_until_quiet
from conftest import write_result
from test_supervisor_web import call, home, web  # noqa: F401  (fixtures)

BLOCKING = {"id": "A1", "what": "Add the API key", "blocking": True, "status": "open"}
WAIT = [{"text": "Delete the old data?", "kind": "wait"}]
# name: (reason, return_to, extra front matter, item id, command, status after it)
REASONS = {
    "question": ("uiux has questions: Which logo?; Dark or light?", None, {}, "", 'koi retry {t} --note "your answer"', "in_progress"),
    "decision": ("builder needs a decision", None, {}, "", 'koi retry {t} --note "your answer"', "in_progress"),
    "failed too often": ("programmer failed 3 times; last: exit 1", None, {}, "", "koi retry {t}", "in_progress"),
    "re-planned": ("tests fail (already re-planned 2x)", "testing", {}, "", "koi retry {t}", "testing"),
    "conflict": ("conflicts in a.py; resolver budget 3 of 3 spent", "ready_to_merge", {"branch": "koi/x"}, "",
                 "koi config set limits.max_resolver_runs 4 && koi retry {t}", "in_progress"),
    "budget": ("ticket budget of $5.00 used up", None, {}, "", "koi config set billing.per_ticket_usd 13 && koi retry {t}", "in_progress"),
    "no branch": ("ready to merge but its branch is missing", "ready_to_merge", {"branch": "koi/gone"}, "",
                  "koi retry {t} --to in_progress", "in_progress"),
    "check timeout": ("the full check timed out 3 times (limit 20 min, git.check_timeout_min): a test may hang", None, {}, "",
                      "koi retry {t}", "in_progress"),
    "blocking action": ("blocking human action open: Add the API key", "done", {"human_actions": [BLOCKING]}, "A1",
                        "koi todo done {t} A1", "done"),
    "merged, nothing open": ("blocking human action open: Add the API key", "done", {}, "", "koi done {t}", "done"),
    "planner question": ("planner has questions: Delete the old data?", "backlog", {"questions": questions.normalize(WAIT)}, "Q1",
                         'koi todo answer {t} Q1 "your answer"', "needs_human"),  # koi moves it at its next tick
}


@pytest.fixture
def cfg7(web):  # noqa: F811
    """(cfg, store, board, url) of a project whose tickets cost $7.40 each."""
    cfg = config.load("webby")
    return cfg, Store(cfg.db_path), Board.for_config(cfg), web


def koi(*argv):
    return cli.main(["-p", "webby", *argv])


def surfaces(ctx, capsys):
    """place -> ([ticket ids it lists], its whole text). Counts are checked here: all must be the same."""
    cfg, store, board, url = ctx
    get = lambda path: json.loads(call(url + path)[1])
    capsys.readouterr()
    out = {}
    assert koi("todo", "--json") == 0
    rows = json.loads(capsys.readouterr().out)
    out["json"] = [r["ticket"] for r in rows], json.dumps([r["command"] for r in rows])
    for name, argv in {"todo": ["todo"], "todo ls": ["todo", "ls"], "todo -v": ["todo", "-v"], "status": ["status"]}.items():
        assert koi(*argv) == 0
        text = capsys.readouterr().out
        if name == "status":
            assert int(re.search(r"needs you (\d+)", text).group(1)) == len(rows)
            you = re.search(r"^YOU( .*\n(?: .*\n)*)", text, re.M)  # the YOU rows, up to NEXT or a blank line
            text = re.sub(r"^ +", "", you[1], flags=re.M) if you else ""
        out[name] = re.findall(r"^(?:Ticket:\s+)?(T-\d+)\b", text, re.M), text
    text = ops.status_text(cfg, store, board, running=True)
    assert (f"Needs you ({len(rows)}):" in text) == bool(rows)
    text = "\n".join(ln for ln in text.partition("Needs you (")[2].splitlines() if ln.startswith("  T-"))
    out["telegram"] = re.findall(r"^  (T-\d+)", text, re.M), text
    d = digest.build(cfg, store, board)
    out["digest"] = [r["id"] for r in d.needs_you], digest.render(d)
    assert f"Needs you ({len(rows)}):" in digest.render(d)
    dash = get("/api/gates")["gates"] + get("/api/gates")["holds"] + get("/api/questions")["questions"] + get("/api/actions")["actions"]
    out["dashboard"] = [r["ticket"] for r in dash], json.dumps(dash)
    assert get("/api/overview")["projects"][0]["needs_you"] == len(rows)
    return out


@pytest.mark.parametrize("name", REASONS)
def test_every_reason_shows_everywhere_with_a_command_that_works(cfg7, capsys, monkeypatch, name):
    why, return_to, meta, item, command, after = REASONS[name]
    cfg, store, board, _ = cfg7
    monkeypatch.setattr(Store, "cost_for_ticket", lambda self, tid: 7.4)
    e = make_engine(cfg, None)
    t = board.create("Card", "## Goal\nx\n", status="in_progress", **meta)
    e._needs_human(t, why, return_to=return_to)
    command = command.format(t=t.id)
    for place, (ids, text) in surfaces(cfg7, capsys).items():
        assert ids == [t.id], place
        if place in ("json", "digest"):  # koi status counts and names them, koi todo has the commands
            assert command in text.replace('\\"', '"'), place
    [n] = needs.items(cfg, store, board.tickets())
    assert (n.id, n.command, n.waits) == (item, command, True)
    for part in command.split(" && "):
        assert koi(*shlex.split(part)[1:]) == 0, part
    assert board.get(t.id).status == after
    assert {p: ids for p, (ids, _) in surfaces(cfg7, capsys).items() if ids} == {}
    if name == "budget":
        assert config.load("webby").billing.per_ticket_usd > 7.4  # else the next tick holds it again
    if name == "conflict":
        assert config.load("webby").limits.max_resolver_runs == 4


def test_the_telegram_command_works(cfg7):
    from types import SimpleNamespace

    from koi.telegram import TelegramBot
    cfg, store, board, _ = cfg7
    t = board.create("Card", "", status="needs_human")
    board.update(t.id, log="needs human: uiux has questions: Which logo?")
    assert f"  {t.id} [blocks only this ticket] uiux has questions: Which logo?  (/retry {t.id} your answer)" in ops.status_text(cfg, store, board, True)
    TelegramBot(SimpleNamespace(cfg=cfg, store=store, board=board), [1], transport=None).handle(f"/retry {t.id} the blue one")
    assert "human note: the blue one" in board.get(t.id).body and needs.items(cfg, store, board.tickets()) == []


@pytest.mark.parametrize("status", ["done", "paused", "planned"])
def test_a_closed_or_moved_ticket_is_not_listed(cfg7, capsys, status):
    _, _, board, _ = cfg7
    t = board.create("Card", "", status="needs_human", questions=questions.normalize(["Port?"]) if status != "planned" else None)
    board.update(t.id, log="needs human: programmer failed 3 times; last: x")
    assert surfaces(cfg7, capsys)["todo"][0]
    ops.set_status(board, t.id, status, "moved")
    assert {p for p, (ids, _) in surfaces(cfg7, capsys).items() if ids} == set()


def test_all_kinds_count_the_same_and_what_holds_work_comes_first(cfg7, capsys):
    cfg, store, board, _ = cfg7
    a = board.create("Later", "", status="done", human_actions=[{**BLOCKING, "blocking": False}])
    q = board.create("Asked", "", status="planned", questions=questions.normalize([{"text": "Colour?", "default": "blue"}]))
    g = board.create("Look", "", status="paused", gate=gates.new_gate(None, "approve", [], None, "2026-12-23T10:00:00+00:00"))
    h = board.create("Held", "", status="needs_human", human_actions=[BLOCKING])  # held for its own reason: both show
    assert [(n.kind, n.ticket) for n in needs.items(cfg, store, board.tickets())] == [
        ("gate", g.id), ("hold", h.id), ("action", h.id), ("action", a.id), ("question", q.id)]
    want = sorted([a.id, q.id, g.id, h.id, h.id])
    got = {p: sorted(ids) for p, (ids, _) in surfaces(cfg7, capsys).items() if p != "status"}
    assert got == {p: want for p in got}


def test_the_reason_is_the_one_of_this_wait():
    log = ("- 2026-12-23 10:00 needs human: planner needs a decision\n- 2026-12-23 11:00 human: retry from backlog\n"
           "- 2026-12-23 12:00 needs human: uiux has questions: One?\nmore of it\n- 2026-12-23 12:01 other\nnot this\n")
    assert needs.held(log) == ("uiux has questions: One?\nmore of it", "2026-12-23 12:00")
    assert needs.held(log + "- 2026-12-23 13:00 human: moved to needs_human\n") == (needs.BY_HAND, "2026-12-23 13:00")
    assert needs.held("- needs human: by an old koi\n") == ("by an old koi", "") and needs.held("no log") == (None, "")
    assert needs.asked("uiux has questions: One?; Two?") == ["One?", "Two?"] and needs.asked("x failed") == []


def test_an_open_planner_question_does_not_hide_another_reason(cfg7):
    cfg, store, board, _ = cfg7
    t = board.create("Card", "", status="needs_human", questions=questions.normalize(["Port?"]))
    board.update(t.id, log="needs human: ticket budget of $5.00 used up")
    assert [n.kind for n in needs.items(cfg, store, board.tickets())] == ["hold", "question"]


def test_an_agents_question_from_a_real_run(cfg):
    def agent(role, spec):
        write_result(spec, {"status": "needs_human", "human_only": True, "questions": ["Which key?\nThe old one?"]})
    e = make_engine(cfg, agent)
    t = e.board.create("Job", status="planned", role="programmer")
    run_until_quiet(e, 3)
    [n] = needs.items(cfg, e.store, e.board.tickets())
    assert (n.ticket, n.text) == (t.id, "programmer has questions: Which key? The old one?") and n.since
    assert n.command in e.store.events(20)[0]["message"] or any(n.command in x["message"] for x in e.store.events(50))


def test_a_dropped_ticket_asks_for_nothing():
    from types import SimpleNamespace
    t = SimpleNamespace(id="T-1", status="dropped", meta={"human_actions": [BLOCKING], "questions": questions.normalize(["Port?"])})
    assert needs.open_actions(t) == [] and needs.open_questions(t) == [] and needs.hold(t) is None


def test_json_only_lists(cfg7):
    with pytest.raises(SystemExit) as e:
        koi("todo", "done", "T-1", "A1", "--json")
    assert e.value.code == 2


def test_a_failed_tool_update_can_be_dismissed_in_the_dashboard(cfg7, monkeypatch):
    from koi import tool_update
    failures = [{"id": "update", "blocking": False, "what": "agent tools were not updated: boom", "how": "koi job run tool_update"}]
    monkeypatch.setattr(tool_update, "failures", lambda cfg: failures)
    monkeypatch.setattr(tool_update, "dismiss", lambda cfg: failures.clear())
    url = cfg7[3]
    [row] = json.loads(call(url + "/api/actions")[1])["actions"]
    assert (row["kind"], row["ticket"], row["id"]) == ("tools", "TOOLS", "update")
    assert call(url + "/api/actions/TOOLS/update/resolve", {"project": "webby"})[0] == 200
    assert json.loads(call(url + "/api/actions")[1])["actions"] == []


def test_the_dashboard_script_draws_holds_as_text_only():
    from koi.web import assets
    assert "holds.js" in assets.JS_PARTS and 'id="holdsList"' in assets.page_source()
    assert "innerHTML" not in (assets.JS_DIR / "holds.js").read_text()
