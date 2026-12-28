"""The short Telegram messages koi sends by itself (T-493): the fact, then the number, on one line; a second line only
for what to do. The approved look is docs/glance-more.md ("Telegram"). Pure: data in, text out.

The event log and the console keep the long sentence of the call; `Notifier` pushes these instead."""

from __future__ import annotations

import datetime as dt

from koi import glance, pause, times
from koi.textfmt import clip

LINE = 60  # characters of the first line
TITLE = 40
MAX_IDS = 4  # ticket ids named in one line
DOES = "→ "


def _line(symbol: str, head: str, tail: str = "", sep: str = " · ") -> str:
    """`✗ head · tail` in LINE characters: only the tail is cut (its time tokens first become local times)."""
    text = f"{glance.symbol(symbol)} {head}"
    room = max(12, LINE - len(text) - len(sep))
    return text + (sep + clip(times.localize(tail), room) if tail else "")


def _todo(line: str, *steps: str) -> str:
    """The line with what to do below it. Steps are never cut: they are commands."""
    return "\n".join([line, *(DOES + s for s in steps if s)])


def _show(tid: str, line: str) -> str:
    """Where the rest of a cut line is."""
    return f"all of it: /show {tid}" if line.endswith("...") else ""


def _plural(n: int, noun: str) -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}"


# ---------------------------------------------------------------- usage and pauses
def paused(info: dict, used: dict, until: dt.datetime) -> str:
    """`info`: `pause.info_of_gate`; `used`: % used by window name."""
    cause = info.get("cause") or "usage_pause"
    window = info.get("window") or {"week_pace": "week", "session_pace": "session"}.get(cause, "")
    pct = used.get(window)
    if cause == "usage_line":
        what = window or "usage"
    elif info.get("hit"):  # a run was refused: the windows koi reads do not explain it
        what, pct = "usage limit", None
    else:
        what = glance.cause_word(cause)
    who = f"{pause.tool_name(info['tool'])} paused" if info.get("tool") else "paused"
    number = "" if pct is None else f" {pct:.0f}%"
    return _line("off", f"{who} · {what}{number} · until {times.clock(until)}")


def tool_paused(tool: str, until: dt.datetime | str) -> str:
    return _line("off", f"{pause.tool_name(tool)} paused · usage limit · until {times.clock(until)}")


def ai_outage(tool: str, until: dt.datetime | str) -> str:
    return _line("off", f"{pause.tool_name(tool)} waits · AI service down · until {times.clock(until)}")


def stopped_agents(n: int, over: list[tuple[str, float]], until: dt.datetime) -> str:
    what = ", ".join(f"{name} {pct:.0f}%" for name, pct in over)
    return _line("off", f"stopped {_plural(n, 'agent')} · {what} · until {times.clock(until)}")


def running(used: dict | None = None, why: str = "pause over") -> str:
    """koi goes on: with the usage when it was just read, else with why."""
    return _line("on", "running", ", ".join(f"{name} {pct:.0f}%" for name, pct in (used or {}).items()) or why)


def usage_unknown() -> str:
    return _todo(_line("you", "can't read your Claude usage", "1 agent at a time"),
                 "log in with claude on koi's machine, check with koi usage")


def usage_readable() -> str:
    return _line("ok", "Claude usage is readable again")


def spend(warning: str) -> str:
    """`warning`: `daily spend $8.10 of $10.00`."""
    return _line("you", warning)


def no_docker(reason: str, hint: str) -> str:
    return _todo(_line("failed", "no docker", reason), hint)


def login_failed(who: str, fix: str) -> str:
    return _todo(_line("off", "paused", f"can't log in to {who}"), f"{fix}, restart koi and run koi resume")


# ---------------------------------------------------------------- the project
def idle() -> str:
    return _line("ok", "all work done", "send me an idea")


def blocked(detail: str) -> str:
    return _todo(_line("you", detail), "/status")


def updated() -> str:
    return _line("on", "koi updated itself, restarting")


def mcp_down(name: str, kind: str, hint: str) -> str:
    return _todo(_line("failed", f"MCP {name} down", kind), hint)


def mcp_up(name: str) -> str:
    return _line("ok", f"MCP {name} works again")


def tests_fail(branch: str, tid: str, flaky: bool = False) -> str:
    return _line("you" if flaky else "failed", f"{tid} created", f"{'flaky' if flaky else 'failing'} tests on {branch}")


def host_tests_fail(host: str, places: str, link: str) -> str:
    return _todo(_line("you", f"tests on {host} keep failing", places), link or "koi todo")


def job_failed(name: str, result: str) -> str:
    return _todo(_line("failed", f"job {name} failed", result), f"koi job show {name}")


def fetch_failed(name: str, result: str, again: str) -> str:
    return _todo(_line("failed", f"data {name} failed", result), again)


def data_items(text: str) -> str:
    """`text`: the notice of `data_requests.due_notice`, one `- ` line per item."""
    items = [x[2:] for x in text.splitlines() if x.startswith("- ")]
    return _todo(_line("you", "data for agents", items[0] if len(items) == 1 else f"{_plural(len(items), 'item')} to allow or skip"),
                 "koi todo")


# ---------------------------------------------------------------- tickets
def merged(ids: list[str], cost: float) -> str:
    names = " ".join(ids[:MAX_IDS]) + (f" +{len(ids) - MAX_IDS}" if len(ids) > MAX_IDS else "")
    return _line("ok", f"{names} merged", f"${cost:.2f}" if cost >= 0.005 else "")


def ready_to_merge(tid: str, title: str, link: str, partners: list[str]) -> str:
    return _todo(_line("you", f"{tid} ready to merge", clip(title, TITLE)), link,
                 f"together with {', '.join(partners)}" if partners else "")


def approval(tid: str, title: str, checklist: list[str], ok: str, change: str, changed: str = "") -> str:
    """The checklist and what `changed` since the last OK are part of the question, so they stay whole."""
    return _todo("\n".join([_line("you", f"{tid} waits for your OK", clip(title, TITLE)), *([changed] if changed else []),
                            *(f"☐ {c}" for c in checklist)]),
                 f"OK: {ok}", f"change something: {change}")


def asks(tid: str, question: str, answer: str) -> str:
    """A question is the message: never cut."""
    return _todo(f"{glance.symbol('you')} {tid} asks: {question}", answer)


def held(tid: str, why: str, todo: str) -> str:
    line = _line("you", f"{tid} needs you", why, ": ")
    return _todo(line, todo, _show(tid, line))


def run_warning(tid: str, text: str) -> str:
    """A running agent loops or is stuck (`koi.run_warnings`). It goes on: only the person knows whether that is fine."""
    return _todo(_line("you", tid, text, ": "), f"look: koi logs {tid}", f"stop it: /pause {tid}")


def failed(tid: str, attempts: int, fault: str, todo: str) -> str:
    line = _line("failed", f"{tid} failed · {_plural(attempts, 'attempt')}", fault)
    return _todo(line, todo, _show(tid, line))


def human_action(tid: str, what: str, how: str = "") -> str:
    line = _line("you", f"{tid} needs you", what, ": ")
    return _todo(line, " ".join(how.split()) or f"/show {tid}", _show(tid, line) if how else "")


def house_rule(tid: str, name: str, text: str, accept: str, dismiss: str) -> str:
    """The rule is what the person decides about: whole."""
    return _todo(_line("you", f"{tid} proposes a rule", name, ": ") + f"\n{text}", f"accept: {accept}", f"dismiss: {dismiss}")


# ---------------------------------------------------------------- releases and deploys
def released(tag: str, tickets: int) -> str:
    return _line("ok", f"release {tag}", _plural(tickets, "ticket") if tickets else "")


def hotfix_released(tid: str, tag: str) -> str:
    return _line("ok", f"{tid} hotfix released", tag)


def release_failed(why: str) -> str:
    """`why`: the release error; its first line says what failed, the rest is output."""
    first = (why.strip().splitlines() or [""])[0]
    if " failed on the release (exit " in first:  # the command may be longer than the line
        first = "tests, exit " + first.rsplit("(exit ", 1)[1].split(")")[0]
    return _todo(_line("failed", "release failed", first), "koi logs --events")


def not_restarted(tag: str, branch: str) -> str:
    return _todo(_line("you", f"release {tag} is out", "koi did not restart"),
                 f"put koi's checkout on {branch} at {tag}, then restart koi")


def merge_back(tid: str, tag: str, release_branch: str, work_branch: str) -> str:
    return _todo(_line("you", f"{tid} hotfix {tag} is out", f"not in {work_branch} yet"),
                 f"merge {release_branch} into {work_branch} by hand", f"why: /show {tid}")


def deploy_failed(env: str, result: str, again: str) -> str:
    why = result.removeprefix("deployed, but the ").replace("health check failed: ", "health check: ", 1)
    return _todo(_line("failed", f"deploy {env} failed", why), again)
