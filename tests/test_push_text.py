"""T-493: what koi pushes to Telegram is one short line, plus a line for what to do; log and console keep the sentence."""
import datetime as dt
import json

import pytest

from engine_helpers import FixedBudget, happy_agent, make_engine, run_until_quiet
from koi import config, gates, human_actions, jobs, needs, pause_check, push_text, times
from koi.budget import Gate
from koi.engine import Engine
from koi.notify import Notifier
from koi.release import ReleaseError
from koi.store import Store
from test_release import _dev_setup
from test_time_tokens import server_tz  # noqa: F401

UTC = dt.timezone.utc
SOON = dt.datetime.now(UTC) + dt.timedelta(hours=2)
AT = SOON.astimezone().strftime("%H:%M")
LONG = "Knowledge sources: agents read an Obsidian vault before they plan anything"
USAGE_LINE = {"cause": "usage_line", "window": "session"}

# kind, text, expected first line
SAMPLES = [
    ("pause", push_text.paused(USAGE_LINE, {"session": 90, "week": 3}, SOON), f"‖ paused · session 90% · until {AT}"),
    ("pause", push_text.paused({"cause": "week_pace"}, {"week": 79}, SOON), f"‖ paused · week pace 79% · until {AT}"),
    ("pause", push_text.paused({"cause": "session_pace", "hit": True, "tool": "claude"}, {"session": 36}, SOON),
     f"‖ Claude paused · usage limit · until {AT}"),
    ("pause", push_text.paused({"cause": "api_cap"}, {}, SOON), f"‖ paused · spend cap · until {AT}"),
    ("pause", push_text.tool_paused("codex", SOON), f"‖ codex paused · usage limit · until {AT}"),
    ("ai_outage", push_text.ai_outage("claude", SOON), f"‖ Claude waits · AI service down · until {AT}"),
    ("pause", push_text.stopped_agents(2, [("session", 90.4)], SOON), f"‖ stopped 2 agents · session 90% · until {AT}"),
    ("resume", push_text.running({"session": 3, "week": 40}), "● running · session 3%, week 40%"),
    ("resume", push_text.running(), "● running · pause over"),
    ("budget", push_text.spend("daily spend $8.10 of $10.00"), "! daily spend $8.10 of $10.00"),
    ("usage", push_text.usage_unknown(), "! can't read your Claude usage · 1 agent at a time"),
    ("usage", push_text.usage_readable(), "✓ Claude usage is readable again"),
    ("infra", push_text.no_docker("daemon not running", "start Docker"), "✗ no docker · daemon not running"),
    ("login", push_text.login_failed("Claude", "Run `claude`"), "‖ paused · can't log in to Claude"),
    ("idle", push_text.idle(), "✓ all work done · send me an idea"),
    ("blocked", push_text.blocked("3 ticket(s) need you"), "! 3 ticket(s) need you"),
    ("self_update", push_text.updated(), "● koi updated itself, restarting"),
    ("mcp", push_text.mcp_down("github", "auth", "set the token"), "✗ MCP github down · auth"),
    ("mcp", push_text.mcp_up("github"), "✓ MCP github works again"),
    ("sweep", push_text.tests_fail("dev", "T-9"), "✗ T-9 created · failing tests on dev"),
    ("sweep", push_text.tests_fail("dev", "T-9", flaky=True), "! T-9 created · flaky tests on dev"),
    ("human_action", push_text.job_failed("tool_update", "npm: no answer"), "✗ job tool_update failed · npm: no answer"),
    ("remote_data", push_text.fetch_failed("prod", "exit code 1", "koi -p shop job run data-prod"),
     "✗ data prod failed · exit code 1"),
    ("human_action", push_text.data_items("x:\n- D1 data/a\n- D2 data/b\nAnswer"), "! data for agents · 2 items to allow or skip"),
    ("done", push_text.merged(["T-049"], 1.2), "✓ T-049 merged · $1.20"),
    ("done", push_text.merged([f"T-{i}" for i in range(1, 7)], 0), "✓ T-1 T-2 T-3 T-4 +2 merged"),
    ("ready_to_merge", push_text.ready_to_merge("T-461", LONG, "https://example.org/pull/7", ["T-4"]),
     "! T-461 ready to merge · Knowledge sources: agents read a..."),
    ("needs_human", push_text.approval("T-461", LONG, ["Try it"], "koi todo done T-461 G1", "koi todo answer T-461 G1"),
     "! T-461 waits for your OK · Knowledge sources: agents rea..."),
    ("needs_human", push_text.held("T-5", "ticket budget of $5.00 used up", "/retry T-5"),
     "! T-5 needs you: ticket budget of $5.00 used up"),
    ("needs_human", push_text.failed("T-052", 2, "exit code 1", "/retry T-052"), "✗ T-052 failed · 2 attempts · exit code 1"),
    ("run_warning", push_text.run_warning("T-5", "No output for 10 min"), "! T-5: No output for 10 min"),
    ("run_warning", push_text.run_warning("T-052", "No output for 10 min, still running: pytest -q tests/a.py"),
     "! T-052: No output for 10 min, still running: pytest -q t..."),
    ("needs_human", push_text.asks("T-054", "which server?", "/retry T-054 your answer"), "! T-054 asks: which server?"),
    ("human_action", push_text.human_action("T-055", "add deploy key", "open the settings"), "! T-055 needs you: add deploy key"),
    ("human_action", push_text.house_rule("T-1", "one-clock", "One clock.", "koi a", "koi b"), "! T-1 proposes a rule: one-clock"),
    ("release", push_text.released("v0.10.52", 6), "✓ release v0.10.52 · 6 tickets"),
    ("release", push_text.hotfix_released("T-49", "v1.2.3"), "✓ T-49 hotfix released · v1.2.3"),
    ("release_failed", push_text.release_failed("`pytest -q -n auto --a-long-option --another-option` failed on the release "
                                                "(exit 1); nothing was published.\nsecret output"),
     "✗ release failed · tests, exit 1"),
    ("release_failed", push_text.not_restarted("v1.2.3", "main"), "! release v1.2.3 is out · koi did not restart"),
    ("human_action", push_text.merge_back("T-49", "v1.2.3", "main", "dev"), "! T-49 hotfix v1.2.3 is out · not in dev yet"),
    ("deploy_failed", push_text.deploy_failed("production", "deployed, but the health check failed: exit code 7", "koi x"),
     "✗ deploy production failed · health check: exit code 7"),
    ("deploy_failed", push_text.deploy_failed("dev", "exit code 1", "koi x"), "✗ deploy dev failed · exit code 1"),
]


@pytest.mark.parametrize("kind,text,first", SAMPLES)
def test_first_line_is_the_fact_and_short(kind, text, first):
    lines = text.splitlines()
    assert lines[0] == first and len(first) <= push_text.LINE
    assert "secret" not in text and not times.TOKEN_RE.search(text)


def test_only_the_tail_is_cut_and_the_rest_is_named():
    text = push_text.held("T-5", LONG * 3, "/retry T-5")
    assert len(text.splitlines()[0]) == push_text.LINE
    assert text.splitlines()[1:] == ["→ /retry T-5", "→ all of it: /show T-5"]
    how = "step " * 60
    assert how.strip() in push_text.human_action("T-5", "do it", how)


def test_a_time_token_is_never_cut_in_half():
    text = push_text.held("T-5", f"usage high (resets {times.token(SOON)}), then more words follow here", "x")
    assert times.local(SOON) in text and "+00:00" not in text


def test_a_question_and_a_rule_stay_whole():
    question = "Which server? " + "It matters because of the data. " * 9
    assert question in push_text.asks("T-5", question, "/retry T-5 your answer")
    assert LONG * 3 in push_text.house_rule("T-1", "x", LONG * 3, "a", "b")


def test_times_are_local_and_name_the_day_only_when_far(server_tz):  # noqa: F811
    server_tz("Europe/Madrid")
    now = dt.datetime(2026, 12, 24, 20, 0, tzinfo=UTC)
    assert times.clock(now + dt.timedelta(hours=1), now) == "22:00"
    assert times.clock(now + dt.timedelta(days=2), now) == "Sat 21:00"
    assert times.clock(None) == times.clock("nonsense") == "?"


# ---------------------------------------------------------------- the notifier
@pytest.fixture
def pushed(monkeypatch):
    """What Telegram would get; nothing is sent."""
    sent = []
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:SECRET")
    monkeypatch.setattr(Notifier, "_send", lambda self, chat, text, mark="🐟 ": sent.append(mark + text))
    return sent


def test_push_is_short_and_log_and_console_keep_the_sentence(cfg, pushed, capsys):
    store = Store(cfg.db_path)
    n = Notifier(store, [1])
    n("the whole sentence", kind="done", short="✓ short")
    n("no short one", kind="error")
    n("quiet", push=False, short="never sent")
    assert pushed == ["✓ short", "🐟 no short one"]
    assert [e["message"] for e in store.events(3)] == ["quiet", "no short one", "the whole sentence"]
    err = capsys.readouterr().err
    assert "the whole sentence" in err and "✓ short" not in err


def test_the_project_is_named_only_when_there_are_several(cfg, pushed, monkeypatch):
    n = Notifier(Store(cfg.db_path), [1], echo=False, project="shop")
    monkeypatch.setattr(config, "projects", lambda: ["shop"])
    n("x", kind="done", short="✓ T-1 merged")
    monkeypatch.setattr(config, "projects", lambda: ["shop", "blog"])
    n("x", kind="done", short="✓ T-1 merged\n→ go")
    n("x", kind="pause", short="‖ paused")  # the account, not a project
    assert pushed == ["✓ T-1 merged", "✓ T-1 merged · shop\n→ go", "‖ paused"]


# ---------------------------------------------------------------- the engine passes the right data
def real_engine(cfg, script=happy_agent, budget=None):
    """`make_engine` with koi's own Notifier."""
    e = make_engine(cfg, script, budget)
    e.notify = Notifier(e.store, [1], echo=False, project=cfg.name)
    return e


def logged(e, kind):
    return [r["message"] for r in e.store.events(200) if r["kind"] == kind]


def test_a_ticket_merges_with_one_short_line(cfg, pushed):
    cfg.git.auto_merge = True
    e = real_engine(cfg)
    t = e.board.create("Add a feature")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "done"
    line = next(x for x in pushed if "merged" in x)
    assert line.startswith(f"✓ {t.id} merged") and "\n" not in line
    assert logged(e, "done") == [f"{t.id} “Add a feature” merged into {cfg.git.work_branch} ✔"]


def test_pause_and_resume(cfg, pushed):
    e = real_engine(cfg)
    windows = [{"name": "session", "pct": 90}, {"name": "week", "pct": 3}]
    e._pause_for("usage high", SOON, Gate(0, "usage high", SOON, "stop_line", window="session", cause="usage_line", windows=windows))
    assert pushed[0] == f"‖ paused · session 90% · until {AT}"
    assert logged(e, "pause") == [f"Pausing: usage high. Resuming at {times.token(SOON)}."]
    assert json.loads(e.store.get("pause_info"))["window"] == "session"
    e._pause_for("no gate", None)
    assert any(x.startswith("‖ paused · usage · until ") for x in pushed)
    e.store.set("paused_until", (dt.datetime.now(UTC) - dt.timedelta(minutes=1)).isoformat())
    assert not e.usage_paused() and pushed[-1] == "● running · pause over"


def test_resume_after_a_new_look_shows_the_usage(cfg, pushed):
    class Budget(FixedBudget):
        def check_now(self, age):
            pass

        def gate(self, fresh=False):
            return Gate(2, "ok", kind="full", windows=[{"name": "session", "pct": 3}])

    e = real_engine(cfg, budget=Budget())
    e.store.set("paused_until", SOON.isoformat())
    sup = type("Sup", (), {"sub_budget": e.budget, "engines": {"a": e}})
    pause_check.recheck(sup)
    assert pushed == ["● running · session 3%"]


def test_needs_human_shows_the_whole_question_and_how_to_answer(cfg, pushed):
    e = real_engine(cfg)
    t = e.board.create("Job")
    question = "Which of the two servers may hold the customer data; the old one, or the new one in the other region?"
    e._needs_human(e.board.get(t.id), f"planner has questions: {question}")
    assert pushed == [f"! {t.id} asks: {question}\n→ /retry {t.id} your answer"]
    assert question in logged(e, "needs_human")[0] and "“Job” needs you" in logged(e, "needs_human")[0]


def test_needs_human_after_failures_counts_them(cfg, pushed):
    cfg.limits.max_attempts = 1
    e = real_engine(cfg)
    t = e.board.create("Job")
    e._fail(e.board.get(t.id), "architect", "exit code 1")
    assert pushed == [f"✗ {t.id} failed · 1 attempt · exit code 1\n→ /retry {t.id}"]
    e.board.update(t.id, attempts=0)
    e._needs_human(e.board.get(t.id), "ready to merge but its branch is missing")
    assert pushed[1] == f"! {t.id} needs you: ready to merge but its branch is missing\n→ koi retry {t.id} --to in_progress"


def test_approval_keeps_the_checklist_and_both_answers(cfg, pushed):
    e = real_engine(cfg)
    t = e.board.create("Job")
    stage = type("Stage", (), {"id": "approve", "checklist": ["Try it on a phone"]})
    e._ask(e.board.get(t.id), None, stage, None)
    t = e.board.get(t.id)
    ok, change = gates.commands(t, t.meta["gate"])
    assert pushed == [f"! {t.id} waits for your OK · Job\n☐ Try it on a phone\n→ OK: {ok}\n→ change something: {change}"]


def test_human_action_and_job_failure(cfg, pushed):
    e = real_engine(cfg)
    t = e.board.create("Job")
    e._record_human_actions(t, "programmer", {"human_actions": [{"what": "add deploy key", "how": "open the settings"}]})
    assert pushed == [f"! {t.id} needs you: add deploy key\n→ open the settings"]
    assert human_actions.open_actions(e.board.get(t.id))
    job = jobs.Job(name="nightly", title="A job", when="idle", max_minutes=1, fn=lambda e: "")
    thread = type("Dead", (), {"is_alive": lambda self: False})()
    jobs._workers(e)["nightly"] = (job, dt.datetime.now(UTC), thread, {"ok": False, "result": "npm: no answer"})
    jobs._collect(e, dt.datetime.now(UTC))
    assert pushed[1] == "✗ job nightly failed · npm: no answer\n→ koi job show nightly"


def test_deploy_failure_leaves_the_output_out(cfg, pushed, tmp_path):
    e = real_engine(cfg)
    state = {"sha": "c14eff0" * 5, "tag": None, "health": "", "started": dt.datetime.now(UTC).isoformat(),
             "ws": str(tmp_path / "ws"), "folder": None, "output": "customer data", "log": "/x/log", "step": "deploy"}
    e._deploy_finish("production", state, "exit code 1")
    assert pushed == [f"✗ deploy production failed · exit code 1\n→ koi -p {cfg.name} job run deploy-production"]
    assert "customer data" in logged(e, "deploy_failed")[0]


def test_a_release_whose_tests_fail_says_so(cfg, pushed, tmp_path):
    _dev_setup(cfg, tmp_path)
    cfg.git.verify_command = "pytest"
    e = real_engine(cfg)
    e.runner.verify_result = (7, "1 failed")
    with pytest.raises(ReleaseError) as err:
        e.release()
    assert push_text.release_failed(str(err.value)).startswith("✗ release failed · tests, exit 7\n")
    e.runner.verify_result = (0, "")
    version = e.release()
    assert pushed == [f"✓ release v{version}"] and f"released v{version} (" in logged(e, "release")[0]


def test_chat_command_is_the_telegram_form():
    assert needs.chat_command("T-1", 'koi retry T-1 --note "your answer"') == "/retry T-1 your answer"
    assert needs.chat_command("T-1", "koi config set x 1 && koi retry T-1") == ""


def test_the_engine_builds_a_notifier_that_knows_its_project(cfg):
    assert Engine(cfg, budget=FixedBudget()).notify.project == cfg.name
