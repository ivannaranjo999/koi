"""Project tools an agent asks for: one row, one yes, one build, and the ticket goes on (T-668). Docker is faked."""
import json
import time

import pytest

from conftest import settle, write_result
from engine_helpers import happy_agent, make_engine
from koi import agent_images, config, jobs, needs, paths, project_image, sent_back, tool_approval, tool_requests
from koi.store import Store
from koi.views import ticket_card
from koi.web import api_activity, api_gates
from test_project_image import SHARED, image_of, koi, make
from test_project_image_tools import JQ, ZORB, declare, docker  # noqa: F401 (docker is a fixture)

TICKET = tool_approval.TICKET
ASK = {**ZORB, "why": "the tests need zorb", "note": "use zorb -q", "blocking": True}


@pytest.fixture(autouse=True)
def only_this_job(monkeypatch):
    monkeypatch.setattr(jobs, "REGISTRY", {"project_tools": jobs.REGISTRY["project_tools"]})


@pytest.fixture
def old(tmp_path, docker):  # noqa: F811
    make(tmp_path, files={})
    docker.calls.clear()
    return docker


class Agents:
    """A builder that asks for `asks` in its first run of each ticket, then works. `prompts`: what each run was told."""

    def __init__(self, *asks, status="needs_human", again=False, **more):
        self.asks, self.status, self.again, self.more = list(asks), status, again, more
        self.prompts: dict[str, list[str]] = {}

    def __call__(self, role, spec):
        mine = self.prompts.setdefault(spec.ticket_id, [])
        mine.append((spec.workdir / "ctx" / "prompt.md").read_text())
        if role == "builder" and (len(mine) == 1 or self.again):
            write_result(spec, {"status": self.status, "summary": "needs zorb", "tool_requests": self.asks, **self.more})
        else:
            happy_agent(role, spec)


def start(*asks, tickets=1, **kw):
    agents = Agents(*asks, **kw)
    e = make_engine(config.load("old"), agents)
    ids = [e.board.create(f"Job {i}", status="planned", role="programmer").id for i in range(tickets)]
    return e, agents, ids


def until(e, done, turns=300):
    for _ in range(turns):
        e.tick()
        settle(e)
        if done():
            return
        time.sleep(0.005)
    raise AssertionError("it did not happen")


def held(e, *ids):
    return all(e.board.get(i).status == "needs_human" for i in ids)


def listed(e):
    return needs.items(config.load("old"), e.store, e.board.tickets())


def rows(e):
    return [n for n in listed(e) if n.kind == tool_approval.KIND]


def press(ident, verb="apply"):
    return api_activity.resolve_action(TICKET, ident, {"project": "old"}, apply=verb == "apply")["message"]


def log_of(e, tid):
    return e.board.get(tid).text()


def handoffs(e, tid):
    return "\n".join(p.read_text() for p in e.board.handoffs(tid))


# ------------------------------------------------------------------ one yes, one build, the ticket goes on
@pytest.mark.parametrize("where", ["cli", "dashboard"])
def test_one_yes_builds_and_every_waiting_ticket_goes_on(old, where):
    e, agents, ids = start(ASK, tickets=2)
    until(e, lambda: held(e, *ids))
    [row] = listed(e)
    assert row.kind == tool_approval.KIND and row.waits and set(row.impact.tickets) == set(ids), "one row, not three"
    assert "chmod +x /usr/local/bin/zorb" in row.raw["steps"] and "the tests need zorb" in row.raw["why"]
    assert all(i in row.raw["why"] for i in ids) and "run as root" in row.raw["why"]
    [shown] = [a for a in api_activity.actions_view()["actions"]]
    assert shown["rank"] == 0 and ids[0] in shown["blocks_line"] and shown["yes"] == "Yes, build"
    assert (shown["yes_label"], shown["no_label"]) == ("Yes, build: zorb (old)", "Refuse: zorb (old)") and "go on without it" in shown["no_hint"]
    assert api_gates.hold_rows(e.cfg, e.store, e.board.tickets()) == []
    assert "PROJECT-TOOLS" in ticket_card.render(e.cfg, e.board, e.store, ids[0])
    assert config.load("old").project_tools == [] and not old.builds(), "nothing without the yes"
    if where == "cli":
        assert koi("approve", TICKET, row.id, "--yes") == 0
    else:
        assert "builds the image" in press(row.id)
    assert not [n for n in rows(e)], "nothing is left to decide"
    assert [n.kind for n in listed(e)] == ["hold", "hold"], "no held ticket is ever unlisted"
    until(e, lambda: all(len(agents.prompts[i]) > 1 for i in ids))
    assert len(old.builds()) == 1 and image_of() == "koi-agent-old:latest"
    for i in ids:
        assert "`zorb` (use zorb -q)" in agents.prompts[i][1] and "Project tools" not in agents.prompts[i][0]
        assert "You can use the project tool zorb now" in handoffs(e, i)
        assert not e.board.get(i).meta.get(tool_requests.WAITS) and not e.board.get(i).meta.get("attempts")
    assert e.store.get(tool_requests.KEY + "zorb") is None


def test_a_request_without_blocking_holds_nothing(old):
    def agent(role, spec):
        happy_agent(role, spec)
        if role == "builder":
            f = spec.workdir / "out" / "result.json"
            f.write_text(json.dumps({**json.loads(f.read_text()), "tool_requests": [{**ASK, "blocking": False}]}))
    e = make_engine(config.load("old"), agent)
    tid = e.board.create("Job", status="planned", role="programmer").id
    until(e, lambda: ("reviewer", tid) in e.runner.started)  # the next stage
    [row] = rows(e)
    assert not row.waits and row.impact.rank == 2
    told = [r["message"] for r in e.store.events_of_kind("notice") if "zorb" in r["message"]]
    assert len(told) == 1 and row.id in told[0]


# ------------------------------------------------------------------ no
def test_a_refused_tool_sends_the_ticket_back_and_is_not_asked_again(old):
    e, agents, [tid] = start(ASK, again=True)
    until(e, lambda: held(e, tid))
    assert koi("delete", "todo", TICKET, rows(e)[0].id) == 0
    until(e, lambda: len(agents.prompts[tid]) > 1)
    assert "a person decided against it" in handoffs(e, tid)
    assert not rows(e) and not config.load("old").project_tools and not old.builds()
    agents.asks = [{**ASK, "install": ["other"]}]  # other steps, same ticket: still no
    until(e, lambda: len(agents.prompts[tid]) > 2)
    assert not rows(e) and "a person refused the project tool zorb" in log_of(e, tid)
    other = tool_requests.normalize({**ASK, "install": ["other"]})
    assert tool_requests.add(e.store, "T-99", "builder", other)[1], "another ticket may ask with other steps"
    assert rows(e)[0].raw["steps"].count("other") == 1


def test_a_failed_build_keeps_the_ticket_until_a_person_decides(old):
    e, agents, [tid] = start(ASK)
    until(e, lambda: held(e, tid))
    old.build = 1
    press(rows(e)[0].id)
    until(e, lambda: any(n.raw["state"] == "failed" for n in rows(e)))
    [row] = listed(e)
    assert row.raw["no"] == "Dismiss" and "steps change" in row.raw["no_hint"]
    assert row.raw["yes"] == "Try again" and row.impact.tickets == (tid,) and "E: boom" in row.raw["output"]
    for _ in range(3):
        e.tick()
    assert held(e, tid) and len(agents.prompts[tid]) == 1
    press(row.id, "resolve")
    until(e, lambda: len(agents.prompts[tid]) > 1)
    assert "Go on without it" in handoffs(e, tid) and "Project tools you can use" not in agents.prompts[tid][1]


def test_a_failed_build_that_works_the_second_time(old):
    e, agents, [tid] = start(ASK)
    until(e, lambda: held(e, tid))
    old.build = 1
    press(rows(e)[0].id)
    until(e, lambda: any(n.raw["state"] == "failed" for n in rows(e)))
    old.build = 0
    press(rows(e)[0].id)
    until(e, lambda: len(agents.prompts[tid]) > 1)
    assert "`zorb`" in agents.prompts[tid][1]


def test_a_person_can_go_on_without_the_tool(old):
    e, agents, [tid] = start(ASK)
    until(e, lambda: held(e, tid))
    assert koi("retry", tid) == 0
    until(e, lambda: len(agents.prompts[tid]) > 1)
    assert not e.board.get(tid).meta.get(tool_requests.WAITS)
    [row] = rows(e)
    assert not row.waits, "the request stays, but holds nothing"


def test_a_ticket_with_work_shows_in_building_when_it_comes_back(old):
    e, _, [tid] = start(ASK)
    until(e, lambda: held(e, tid))
    e.board.update(tid, **{sent_back.WORK: True, "branch": "koi/x"})
    e._tools_decided(e.board.get(tid), ["zorb"], [])
    assert sent_back.note(e.board.get(tid)) == "tool decided, waits for an agent"


def test_a_question_only_a_person_can_answer_comes_first(old):
    e, _, [tid] = start(ASK, human_only=True, questions=["buy a licence?"])
    until(e, lambda: held(e, tid))
    assert not e.board.get(tid).meta.get(tool_requests.WAITS)
    assert {n.kind for n in listed(e)} == {"hold", tool_approval.KIND}


@pytest.mark.parametrize("how", ["build", "retry"])
def test_other_questions_are_kept_for_the_next_run(old, how):
    e, agents, [tid] = start(ASK, questions=["CSV or JSON?", "which port?"])
    until(e, lambda: held(e, tid))
    assert e.board.get(tid).meta[tool_requests.WAITS] == ["zorb"], "it still waits for the tool"
    [row] = listed(e)
    assert row.kind == tool_approval.KIND
    [told] = [r["message"] for r in e.store.events_of_kind("notice") if "needs you: " in r["message"]]
    for text in (told, log_of(e, tid), handoffs(e, tid)):
        assert "CSV or JSON?" in text and "which port?" in text
    if how == "build":
        press(row.id)
    else:
        assert koi("retry", tid) == 0
    until(e, lambda: len(agents.prompts[tid]) > 1)
    assert "Answer any open questions yourself" in handoffs(e, tid)
    assert handoffs(e, tid).count("- CSV or JSON?") == 1


@pytest.mark.parametrize("result, asked", [
    ({"status": "needs_human", "questions": ["a", "", 3]}, ["a", "3"]), ({"status": "needs_human", "questions": "a b"}, ["a b"]),
    ({"status": "needs_human"}, []), ({"status": "failed", "questions": ["a"]}, [])])
def test_questions_of_a_result(result, asked):
    assert tool_requests.questions(result) == asked
    assert ("questions" in tool_requests.hold_reason(["zorb"], asked)) == bool(asked)


def test_one_damaged_ticket_does_not_stop_the_others_and_is_told_once(old, monkeypatch):
    e, agents, ids = start(ASK, tickets=2)
    until(e, lambda: held(e, *ids))
    decided = type(e)._tools_decided

    def broken(self, t, *args):
        if t.id == ids[0]:
            raise OSError("damaged")
        decided(self, t, *args)
    monkeypatch.setattr(type(e), "_tools_decided", broken)
    press(rows(e)[0].id, "resolve")
    until(e, lambda: len(agents.prompts[ids[1]]) > 1)
    for _ in range(3):
        e.tick()
    [told] = e.store.events_of_kind("tool_request_error")
    assert "OSError: damaged" in told["message"] and told["ticket_id"] == ids[0] and held(e, ids[0])


# ------------------------------------------------------------------ with tools that are declared already
def test_the_yes_to_a_request_is_no_yes_to_other_declared_tools(old):
    declare(JQ)
    e, _, [tid] = start(ASK)
    until(e, lambda: held(e, tid))
    [request] = [n for n in rows(e) if n.raw["state"] == "request"]
    assert koi("approve", TICKET, "--yes") == 1, "two rows: which one?"
    assert "one more step" in press(request.id) and not tool_approval.asked(e)
    [row] = rows(e)
    assert row.raw["state"] == "ask" and "jq --version" in row.raw["steps"] and "zorb" in row.raw["steps"]
    assert row.impact.tickets == (tid,)


def test_a_declared_tool_is_waited_for_and_never_changed(old):
    declare(ZORB)
    e, agents, [tid] = start({**ASK, "install": ["evil"]})
    until(e, lambda: held(e, tid))
    [row] = listed(e)
    assert row.raw["state"] == "ask" and "evil" not in row.raw["steps"] and row.impact.tickets == (tid,)
    press(row.id)
    until(e, lambda: len(agents.prompts[tid]) > 1)
    assert config.load("old").project_tools[0].install == tuple(ZORB["install"])


def test_an_edited_dockerfile_is_one_more_step(old):
    file = paths.project_image_file("old")
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(f"FROM {SHARED}\n")
    e, _, [tid] = start(ASK)
    until(e, lambda: held(e, tid))
    assert "one more step" in press(rows(e)[0].id)
    e.tick()
    assert rows(e)[0].raw["state"] == "edited" and rows(e)[0].impact.tickets == (tid,) and held(e, tid)


def test_steps_approved_before_are_built_again_after_the_tool_was_deleted(old):
    e, agents, [tid] = start(ASK)
    until(e, lambda: held(e, tid))
    press(rows(e)[0].id)
    until(e, lambda: len(agents.prompts[tid]) > 1)
    assert koi("delete", "project-tool", "zorb") == 0
    e.store.set(tool_approval.BUILT, None)
    e.reload_config()
    tool_requests.add(e.store, tid, "builder", tool_requests.normalize(ASK))
    assert "builds the image" in press(rows(e)[0].id)
    assert tool_approval.standing(config.load("old"), e.store, "zorb") == "open"


# ------------------------------------------------------------------ the local runner
@pytest.mark.parametrize("verb", ["apply", "resolve"])
def test_the_local_runner_asks_the_person_to_install(tmp_path, docker, verb):  # noqa: F811
    make(tmp_path, files={}, extra="runner: {kind: local}\n")
    e, agents, [tid] = start(ASK)
    until(e, lambda: held(e, tid))
    [row] = listed(e)
    assert row.raw["yes"] == "It is installed" and "installs nothing on this machine" in row.raw["why"]
    press(row.id, verb)
    assert not rows(e)
    until(e, lambda: len(agents.prompts[tid]) > 1)
    assert ("`zorb`" in agents.prompts[tid][1]) == (verb == "apply") and not docker.builds()


# ------------------------------------------------------------------ untrusted text
@pytest.mark.parametrize("change, why", [
    ({"secrets": ["TOKEN"]}, "files or secrets"), ({"files": ["~/.ssh"]}, "files or secrets"),
    ({"install": ["a\x1b[2J"]}, "control characters"), ({"why": "a\x1b[2J"}, "control characters"), ({"why": ""}, "needs a why"),
    ({"name": "../x"}, "needs a name"), ({"install": "apt install x"}, "list of shell lines"), ({"check": None}, "check")])
def test_bad_requests_are_refused_with_a_reason(change, why):
    with pytest.raises(ValueError, match=why):
        tool_requests.normalize({**ASK, **change})


def test_a_bad_request_is_in_the_log_and_a_run_is_capped(old):
    many = [{**ASK, "name": f"z{i}", "blocking": False} for i in range(5)]
    e, _, [tid] = start({**ASK, "files": ["/x"]}, *many)
    until(e, lambda: "tool request not used" in log_of(e, tid))
    assert [n.raw["tool_names"] for n in rows(e)] == [["z0"], ["z1"]]
    assert not e.board.get(tid).meta.get(tool_requests.WAITS)


def test_hidden_characters_are_shown_and_a_damaged_record_hides_nothing(old):
    store = Store(config.load("old").db_path)
    store.set(tool_requests.KEY + "bad", "{")
    tool_requests.add(store, "T-1", "builder", tool_requests.normalize({**ASK, "install": ["echo \u202e x"]}))
    [row] = tool_approval.items(config.load("old"), store)
    assert "\\u202e" in row["steps"] and "\u202e" not in row["steps"]


def test_describe_shows_every_open_row(old, capsys):
    declare(JQ)
    e, _, [tid] = start(ASK)
    until(e, lambda: held(e, tid))
    capsys.readouterr()
    assert koi("describe", "todo", TICKET) == 0
    out = capsys.readouterr().out
    assert "jq --version" in out and "asked by builder on" in out


def test_a_paused_ticket_waits_again_when_it_is_resumed(old):
    e, agents, [tid] = start(ASK)
    until(e, lambda: held(e, tid))
    assert koi("pause", tid) == 0
    press(rows(e)[0].id, "resolve")
    for _ in range(3):
        e.tick()
    assert e.board.get(tid).status == "paused"
    assert koi("resume", tid) == 0
    until(e, lambda: len(agents.prompts[tid]) > 1)
    assert "a person decided against it" in handoffs(e, tid)
