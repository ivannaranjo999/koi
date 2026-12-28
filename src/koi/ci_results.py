"""The test results of a project's git host: which pushed commits koi watches and whether they keep failing (T-591).

Pure: the state (store key `ci_results`, JSON) and what follows from it, no network, no git, no AI. A commit is watched
on a line: `work` (each push to the work branch) or `release`. Two failures in a row on `work`, or one on `release`,
open a series; it ends when the newest result of every failing line is a pass. `engine_parts/ci_watch.py` fills the
state, `koi.ci_host` reads the host.
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Any

from koi import times
from koi.autoideas import Finding
from koi.ci_host import Failure, HostError, Run

NAME = "ci_results"  # the routine, and the store key of the state
PUSH_PREFIX = "ci_push:"  # store keys written by whoever pushed (also the CLI); the running koi moves them to the state
ASKED_KEY = "ci_results_asked"
TICKET = "TESTS"  # pseudo ticket of the Needs you row
ITEM = "host"
LINES = {"work": 2, "release": 1}  # line -> failures in a row that open a series
KEEP = 30  # commits kept per line
FIRST_CHECK = dt.timedelta(minutes=5)
CHECK_EVERY = dt.timedelta(minutes=10)  # while a result is missing
OPEN_EVERY = dt.timedelta(hours=1)  # nothing pending: did a person run the failed tests again?
NO_RUN_AFTER = dt.timedelta(minutes=30)  # no run by then: the host tests nothing for this push
GIVE_UP_AFTER = dt.timedelta(days=1)  # a run that never ends


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def iso(t: dt.datetime) -> str:
    return t.astimezone(dt.timezone.utc).isoformat(timespec="seconds")


def load(store: Any) -> dict:
    try:
        d = json.loads(store.get(NAME) or "{}")
    except (ValueError, TypeError):
        d = {}
    d = d if isinstance(d, dict) else {}
    return {"commits": [], "open": {}, "series": None, "problem": None, "next": "", "checked": "", "host": "GitHub", **d}


def save(store: Any, state: dict) -> None:
    store.set(NAME, json.dumps(state))


def note_push(store: Any, line: str, sha: str, refs: list[str], verified: bool, now: dt.datetime | None = None) -> None:
    """koi pushed `sha`; `refs` = the branch and, for a release, its tag. `verified`: koi's own tests passed on it."""
    store.set(f"{PUSH_PREFIX}{line}:{sha}", json.dumps(
        {"line": line, "sha": sha, "refs": refs, "verified": verified, "at": iso(now or utcnow()), "state": "waiting"}))


def take_pushes(store: Any, state: dict) -> bool:
    """Move the noted pushes into the state and save it; True when there were any. Safe to repeat after a crash."""
    noted = store.state_prefix(PUSH_PREFIX)
    if not noted:
        return False
    known = {(c["line"], c["sha"]) for c in state["commits"]}
    new = [c for v in noted.values() if v and ((c := json.loads(v))["line"], c["sha"]) not in known]
    if new:
        state["commits"] = sorted([*state["commits"], *new], key=lambda c: c["at"])  # stable
        first = iso(dt.datetime.fromisoformat(min(c["at"] for c in new)) + FIRST_CHECK)
        if not (state["problem"] or {}).get("wait"):  # the host said when to come back
            state["next"] = min(state["next"] or first, first)
    save(store, state)
    for key in noted:
        store.set(key, None)
    return True


def of_line(state: dict, line: str) -> list[dict]:
    return [c for c in state["commits"] if c["line"] == line]


def judged(state: dict, line: str) -> list[dict]:
    """The passed and failed commits of a line, oldest first, up to the first one whose result is still missing."""
    out = []
    for c in of_line(state, line):
        if c["state"] == "waiting":
            break
        if c["state"] in ("passed", "failed"):
            out.append(c)
    return out


def to_check(state: dict, asked: bool = False) -> list[dict]:
    """The commits whose result is missing, and each line's newest failure (somebody may have run it again)."""
    out = [c for c in state["commits"] if c["state"] == "waiting"]
    for line in LINES:
        last = judged(state, line)[-1:]
        out += [c for c in last if asked or c["state"] == "failed"]
    return out


def busy(state: dict) -> bool:
    """There is a reason to ask the host again."""
    return bool(state["open"]) or any(c["state"] == "waiting" for c in state["commits"])


def judge(commit: dict, runs: list[Run], workflows: set[str], now: dt.datetime) -> tuple[str, Run | None]:
    """(waiting | passed | failed | ignored | none, the failed run) of one commit."""
    mine = [r for r in runs if r.sha == commit["sha"] and r.ref in commit["refs"] and r.workflow in workflows]
    age = now - dt.datetime.fromisoformat(commit["at"])
    if not mine:
        return ("none" if age > NO_RUN_AFTER else "waiting"), None
    if any(r.state == "running" for r in mine) and age <= GIVE_UP_AFTER:
        return "waiting", None
    failed = next((r for r in mine if r.state == "failed"), None)
    if failed:
        return "failed", failed
    return ("passed" if any(r.state == "passed" for r in mine) else "ignored"), None


def read(host: Any, commits: list[dict], workflows: set[str], now: dt.datetime) -> dict:
    """Ask the host about these commits (on a worker thread: no store). One request for all of them; one more for a
    commit that is older than that list, and up to three for what a failed run says. Returns the updates and the error."""
    updates: list[dict] = []
    try:
        listed = host.runs()
        oldest = min((r.created for r in listed), default="")
        for c in commits:
            found = [r for r in listed if r.sha == c["sha"]]
            if not found and listed and dt.datetime.fromisoformat(oldest) > dt.datetime.fromisoformat(c["at"]):
                found = host.runs(c["sha"])
            state, run = judge(c, found, workflows, now)
            up = {"line": c["line"], "sha": c["sha"], "state": state}
            if c["state"] != "waiting" and state not in ("passed", "failed"):
                continue  # judged before: a run that is repeated right now, or one the host forgot, is no news
            updates.append(up)
            if run is not None:
                up["failure"] = c.get("failure") or vars(Failure(url=run.url))
                if not up["failure"]["job"]:
                    up["failure"] = vars(host.failure(run))
        return {"updates": updates, "error": None}
    except HostError as e:
        return {"updates": updates, "error": e}


def apply(state: dict, updates: list[dict], branches: dict[str, str]) -> None:
    """Take the results over, forget what is too old or of another branch, and open or close the series."""
    new = {(u["line"], u["sha"]): u for u in updates}
    state["commits"] = [{**c, **new.get((c["line"], c["sha"]), {})} for c in state["commits"]]
    state["commits"] = [c for line in LINES for c in of_line(state, line)[-KEEP:] if c["refs"][0] == branches[line]]
    was, state["open"] = state["open"], {}
    for line, needed in LINES.items():
        seq = judged(state, line)
        fails = trailing(seq)
        if len(fails) >= needed or (fails and line in was):
            state["open"][line] = min(was.get(line) or fails[0]["at"], fails[0]["at"])
    if not state["open"]:
        state["series"] = None
    elif not state["series"]:
        line = next(iter(state["open"]))
        state["series"] = {"key": f"ci:{line}:{trailing(judged(state, line))[0]['sha'][:12]}"}


def trailing(seq: list[dict]) -> list[dict]:
    """The failures in a row at the end."""
    n = next((i for i, c in enumerate(reversed(seq)) if c["state"] != "failed"), len(seq))
    return seq[len(seq) - n:]


# ------------------------------------------------------------------ texts
def _place(commit: dict) -> str:
    """`koi/dev`, or `release v1.2.0 (main)`."""
    refs = commit["refs"]
    return f"release {refs[1]} ({refs[0]})" if commit["line"] == "release" and len(refs) > 1 else refs[0]


def _where(failure: dict) -> str:
    return ", ".join(f"{k} {failure[k]}" for k in ("job", "step") if failure.get(k))


def newest_failure(state: dict, line: str) -> dict:
    return judged(state, line)[-1]


def failed_tests(state: dict) -> list[str]:
    """What the newest failures name, without doubles."""
    return list(dict.fromkeys(t for line in state["open"]
                              for t in (newest_failure(state, line).get("failure") or {}).get("tests") or []))


def places(state: dict) -> str:
    return " and ".join(_place(newest_failure(state, line)) for line in state["open"])


def sentence(state: dict) -> str:
    """What fails, where and since when (with a time token): the one text of the open series."""
    parts, seen = [], ""
    for line, since in state["open"].items():
        c = newest_failure(state, line)
        parts.append(f"on {_place(c)} since {times.token(since)}")
        seen = seen or _where(c.get("failure") or {})
    return f"tests on {state['host']} fail {' and '.join(parts)}" + (f": {seen}" if seen else "")


def link(state: dict) -> str:
    return next((u for line in state["open"] if (u := (newest_failure(state, line).get("failure") or {}).get("url"))), "")


def item(store: Any) -> dict | None:
    """The Needs you row (shaped like a human action, plus `url`), or None."""
    state = load(store)
    series = state["series"]
    if not series or series.get("dismissed"):
        return None
    filed = f"koi filed {series['ticket']} for it and" if series.get("ticket") else "koi"
    url = link(state)
    return {"id": ITEM, "kind": "tests", "blocking": False, "what": sentence(state),
            "why": f"{filed} closes this when the tests pass there again", "url": url,
            "how": f"open {url}" if url else f"look at the test runs on {state['host']}"}


def dismiss(store: Any) -> bool:
    """A person saw it: hidden until this series ended and a new one starts. False when nothing is open."""
    state = load(store)
    if item(store) is None:
        return False
    state["series"]["dismissed"] = True
    save(store, state)
    return True


def dismissed_text() -> str:
    """The answer to a person who dismissed the item."""
    return "dismissed; koi says it again only when the tests passed and then fail anew"


def finding(state: dict, verify: str | None) -> Finding:
    """The bug for the open series."""
    line = next(iter(state["open"]))
    c = newest_failure(state, line)
    failure = c.get("failure") or {}
    detail = [f"- {k}: {v}" for k, v in (("Commit", c["sha"]), ("Job", failure.get("job")),
                                         ("Step", failure.get("step"))) if v]
    detail += [f"- Failed test: `{t}`" for t in failure.get("tests") or []]
    if c.get("verified") and verify:
        detail.append(f"\nkoi's own tests (`{verify}`) passed on the same commit, so the two do not agree: look at what "
                      "differs there (versions, environment, missing tools, order or time of the tests).")
    return Finding(source=NAME, key=state["series"]["key"], title=f"Tests on {state['host']} fail on {c['refs'][0]}",
                   why=f"The {sentence(state)}.", where=failure.get("url") or "", kind="bug", severity="failing_test",
                   detail="\n".join(detail))


def last_results(state: dict) -> str:
    """The newest result of each line, or "" without any: `koi/dev 1a2b3c4d passed; release v1.2.0 (main) failed`."""
    out = []
    for line in LINES:
        done = [c for c in of_line(state, line) if c["state"] in ("passed", "failed")][-1:]
        out += [f"{_place(c)} {c['sha'][:8]} {c['state']} (pushed {times.token(c['at'])})" for c in done]
    return "; ".join(out)
