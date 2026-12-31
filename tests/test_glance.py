"""T-486: the short words, window states and bars of docs/glance.md, shared by every surface."""
import datetime as dt
import itertools
import json
import re
from pathlib import Path

import pytest

from koi import glance, queue, speed, usage
from koi.budget import SubscriptionBudget
from koi.store import Store

DOC = (Path(__file__).parents[1] / "docs" / "glance.md").read_text(encoding="utf-8")
NOW = dt.datetime(2026, 12, 8, 12, 0, tzinfo=dt.timezone.utc)


def _doc_words(start, end):
    part = DOC.split(start, 1)[1].split(end, 1)[0]
    cells = [[c.strip() for c in ln.strip("|").split("|")] for ln in part.splitlines() if ln.startswith("| `")]
    return {r[i].strip("`"): r[i + 1].strip("`") for r in cells for i in (0, 2) if r[i]}


def test_every_code_and_cause_has_a_short_word():
    for code in queue.CODES:
        assert code in glance.WORDS and 1 <= len(glance.word(code).split()) <= 3, code
    for cause in speed.CAUSE_LABEL:
        assert cause in glance.CAUSE_WORDS and 1 <= len(glance.cause_word(cause).split()) <= 3, cause


def test_words_are_the_approved_ones():
    codes = _doc_words("Waiting reasons", "Speed causes")
    assert set(codes) == set(queue.CODES) | {"status:<status>"}
    for code, word in codes.items():
        reason = {"data": {"deps": ["T-461"], "partners": ["T-461"]}} if word == "T-461" else None
        assert glance.word(code, reason) == word, code
    causes = _doc_words("Speed causes", "## Terminal")
    assert causes == {c: glance.cause_word(c) for c in speed.CAUSE_LABEL}


def test_blocking_tickets_replace_the_word():
    r = queue.Reason("depends_on", "x", ["T-9"], data={"deps": ["T-461"]})
    assert glance.word("depends_on", r) == glance.word("depends_on", r.to_dict()) == r.to_dict()["short"] == "T-461"
    assert glance.word("ships_with", {"data": {"partners": ["T-1", "T-2", "T-3"]}}) == "T-1 +2"
    assert glance.word("same_files", {"data": {"holders": ["T-1"]}}) == "T-1"
    assert glance.word("same_files", {"data": {"holders": ["T-1", "T-2"]}}) == "same files"
    for data in (None, {}, {"deps": None}, {"deps": []}, {"deps": "T-1"}):  # an older snapshot
        assert glance.word("depends_on", {"data": data}) == "other ticket"


def test_unknown_codes_never_fail():
    assert glance.word("brand_new") == queue.info("brand_new").title
    assert glance.word("status:needs_human") == "you" and glance.word("") == "" == glance.word(None)
    assert glance.cause_word("wip_full") == "merge queue"  # a held limit is a queue code
    assert glance.cause_word(None) == ""


@pytest.mark.parametrize("used, target, line", [
    (36, 13, "███|████░░░░░░░░░░░░░"), (3, 14, "█░░|░░░░░░░░░░░░░░░░░"), (0, 0, "|" + "░" * 20),
    (100, 50, "██████████|██████████"), (36, None, "███████░░░░░░░░░░░░░ "), (140, 120, "█" * 20 + "|"),
    (-5, -5, "|" + "░" * 20), (99.9, None, "█" * 19 + "░ "), (None, None, "░" * 20 + " ")])
def test_bar(used, target, line):
    assert glance.bar(used, target) == line
    assert glance.bar(used, target, unicode=False) == "[" + re.sub("░", "-", line.replace("█", "#")).rstrip() + "]" + (
        " " if target is None else "")


def test_bar_examples_of_the_page_and_constant_length():
    shown = re.findall(r"^\w+ +(\S+) +\d+% +(?:used (\d+), )?target (\w+)$", DOC, re.M)
    assert len(shown) == 5
    used = {"13": 36, "14": 3, "0": 0, "50": 100, "unknown": 36}
    for line, _, target in shown:
        assert glance.bar(used[target], None if target == "unknown" else int(target)).rstrip() == line
    for unicode, size in ((True, 21), (False, 23)):
        for u, p in itertools.product((0, 3, 36, 100, 250), (None, 0, 1, 50, 100, 250)):
            text = glance.bar(u, p, unicode=unicode)
            assert len(text) == size and (unicode or text.isascii())
    assert len(glance.bar(36, 13, width=10)) == 11


def test_agents_in_words():
    assert glance.agents(2, 2) == "2 agents" and glance.agents(1, 1) == "1 agent"
    assert glance.agents(1, 2) == "1 of 2 agents" and glance.agents(0, 1) == "0 of 1 agent"


@pytest.mark.parametrize("args,kw,words", [
    (("full", 2, 2), {}, "2 agents working"),
    (("week_pace", 1, 2), {}, "1 of 2 agents · week pace"),
    (("week_pace", 0, 2), {"paused": True, "until": "11:48"}, "Paused until 11:48 · week pace"),
    (("paused", 0, 2), {"paused": True}, "Paused by you"),
    (("paused", 1, 2), {"paused": True}, "Paused by you · 1 still running"),
    (("no_work", 0, 2), {}, "No work"),
    (("full", 1, 1), {}, "1 agent working"),
    (("held", 0, 2), {}, "Waiting"),
    (("unknown_usage", 1, 2), {}, "1 of 2 agents · usage unknown"),
    (("unknown_usage", 0, 2), {"stop": True}, "Paused · usage unknown"),
])
def test_headline_words_of_each_state(args, kw, words):
    assert glance.headline(*args, **kw) == words


def test_stopped_says_how_to_start():
    assert glance.STOPPED_HINT.replace("\u00a0", " ") == "Stopped · koi up -d"
    assert glance.START == "koi is stopped. Start it with koi up -d."


def _budget(cfg, tmp_path, u):
    return SubscriptionBudget(cfg, Store(tmp_path / "db.sqlite"), fetch=lambda: u, clock=lambda: NOW)


@pytest.mark.parametrize("name", ["session", "week"])
@pytest.mark.parametrize("pace", ["even", "session", "week", "burst"])
def test_window_state_never_contradicts_the_gate(cfg, tmp_path, name, pace):
    """One window alone: `stop` is no new agent, `slow` fewer, `ok` all, whatever the numbers."""
    cfg.billing.max_parallel, cfg.billing.pace = 3, pace
    length = 5 * 3600 if name == "session" else 7 * 86400
    b, seen = _budget(cfg, tmp_path, None), set()
    # None: no reset time; 0 and 1.5: a reset time that cannot be right
    for pct, left in itertools.product((0, 3, 10.4, 30, 49.6, 50, 60, 69.6, 70, 100), (None, 0, .02, .3, .5, .555, .9, 1, 1.5)):
        w = usage.Window(pct, None if left is None else NOW + dt.timedelta(seconds=length * left))
        u = usage.Usage(session=w if name == "session" else None, weeks=[w] if name == "week" else [], subscription=True)
        b.usage = lambda fresh=False, u=u: u
        state = b.windows_info(u)[0]["state"]
        assert {"stop": 0, "slow": 1, "ok": 3}[state] == b._gate().allowed, (pct, left, state)
        seen.add(state)
    assert seen == {"ok", "slow", "stop"}


def test_rows_of_an_older_koi_have_a_state_too():
    row = {"name": "week", "pct": 36, "passed": 13, "ahead": 23, "full": 5, "slow": 10, "resets": "x"}
    assert glance.window_state(row) == "stop"
    assert glance.window_state({**row, "ahead": 8}) == "slow" and glance.window_state({**row, "ahead": 5}) == "ok"
    assert glance.window_state({**row, "state": "ok"}) == "ok"  # the budget's own answer wins
    assert glance.window_state({"name": "week", "pct": None}) == "?" == glance.window_state({})


def test_new_fields_are_only_added(cfg, tmp_path):
    r = queue.Reason("wip_full", "t", ["T-1"]).to_dict()
    assert set(r) == {"code", "title", "group", "icon", "text", "tickets", "blocks", "clears_when", "stage", "data", "short"}
    assert queue.Reason.from_dict({k: v for k, v in r.items() if k != "short"}).to_dict() == r  # an older snapshot
    u = usage.Usage(session=usage.Window(36, NOW + dt.timedelta(hours=4)), subscription=True)
    row = _budget(cfg, tmp_path, u).windows_info(u)[0]
    assert {k: row[k] for k in ("name", "pct", "passed", "target", "ahead", "full", "slow")} == {
        "name": "session", "pct": 36, "passed": 20, "target": 14, "ahead": 22, "full": row["full"], "slow": row["slow"]}
    json.dumps(row)
    info = speed.speed_info(None, running=1, mx=2)
    assert info["button"] == "1 of 2 agents · no work"


def test_warning_words_are_on_the_approved_page():
    page = (Path(__file__).parent.parent / "docs" / "glance.md").read_text()
    for code, word in glance.RUN_WARNINGS.items():
        assert f"| `{code}` | {word} |" in page
    assert glance.warning_word([]) == ""
    assert glance.warning_word([{"code": "errors"}, {"code": "no_output"}]) == "no output +1"
    assert glance.warning_word([{"code": "new_rule"}]) == "new rule"


def test_the_terminal_takes_the_start_command_from_glance():
    views = Path(glance.__file__).parent / "views"
    assert glance.START_LINE == f"start it: {glance.START_COMMAND}"
    assert [p.name for p in sorted(views.glob("*.py")) if glance.START_COMMAND in p.read_text(encoding="utf-8")] == []
