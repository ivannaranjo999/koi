"""Project tools an agent asks for: what it may ask, what koi keeps, and which tickets wait. No AI, nothing is built here.

An agent lists them in result.json as `tool_requests: [{name, why, install, check, note, blocking}]`. The text is
untrusted: a request is only a row of Needs you (`koi.tool_approval`) until a person says yes to its exact steps, which
declares the tool. A request is open until its tool is declared or its steps are refused.

State keys of the project's store, one writer each: `tool_request:<name>` belongs to the running koi (the steps of the
first ticket that asked, and every ticket that did), `tool_refused:<digest>` to the person. A ticket that cannot go on
without the tool is held with the names in its field `waits_for_tools` (`engine_parts/tool_waits.py`)."""
from __future__ import annotations

import datetime as dt
import json
from typing import Any

from koi import project_tools, sent_back

KEY, REFUSED = "tool_request:", "tool_refused:"
WAITS = "waits_for_tools"  # ticket meta: names of the tools it is held for; only meant while it is in needs_human
MAX_PER_RUN = 3
MAX_WHY = 500


def normalize(item: Any) -> dict:
    """{tool, why, blocking} of one request; ValueError with one sentence when koi cannot use it."""
    if not isinstance(item, dict):
        raise ValueError("a tool request must be a mapping with name, why, install and check")
    if item.get("files") or item.get("secrets"):
        raise ValueError("an agent cannot ask for files or secrets of a project tool; only a person adds those")
    [tool] = project_tools.parse([{k: item[k] for k in ("name", "install", "check", "note") if k in item}])
    why = " ".join(item["why"].split()) if isinstance(item.get("why"), str) else ""
    if not why or not why.isprintable():
        raise ValueError(f"the request for the project tool {tool.name} needs a why: one line without control characters")
    return {"tool": tool, "why": why[:MAX_WHY], "blocking": item.get("blocking") is True}


def digest(tool: project_tools.ProjectTool) -> str:
    return project_tools.digest([tool])


def _read(value: str | None) -> dict | None:
    """A stored request with its `tool` parsed; None for a damaged one."""
    try:
        r = json.loads(value or "")
        [tool] = project_tools.parse([r["tool"]])
        return {"tool": tool, "why": str(r["why"]), "at": str(r["at"]), "asked": [[str(t), str(w)] for t, w in r["asked"]],
                "refused_for": [str(t) for t in r.get("refused_for") or []]}
    except (ValueError, TypeError, KeyError, AttributeError):
        return None


def _save(store, request: dict) -> None:
    store.set(KEY + request["tool"].name, json.dumps({**request, "tool": request["tool"].data()}))


def get(store, name: str) -> dict | None:
    return _read(store.get(KEY + name))


def is_refused(store, tool: project_tools.ProjectTool) -> bool:
    return store.get(REFUSED + digest(tool)) is not None


def refuse(store, tool: project_tools.ProjectTool) -> None:
    store.set(REFUSED + digest(tool), dt.datetime.now(dt.timezone.utc).isoformat())


def open_items(cfg, store) -> list[dict]:
    """The requests nobody decided yet, oldest first."""
    declared = {t.name for t in cfg.project_tools}
    found = [r for value in store.state_prefix(KEY).values() if (r := _read(value))]
    return sorted((r for r in found if r["tool"].name not in declared and not is_refused(store, r["tool"])),
                  key=lambda r: (r["at"], r["tool"].name))


def forget_declared(cfg, store) -> None:
    """A declared tool is no request any more: deleting the declaration later must not bring the old one back."""
    for t in cfg.project_tools:
        if store.get(KEY + t.name) is not None:
            store.set(KEY + t.name, None)


def add(store, ticket: str, role: str, new: dict) -> tuple[dict, bool]:
    """Keep the request of one ticket for a tool that is not declared: (the request, is it a new row). One row per tool: a
    ticket that asks for a tool somebody asked for joins that request, whose steps stay. ValueError: a person refused it."""
    tool, old = new["tool"], get(store, new["tool"].name)
    refused_for = list(old["refused_for"]) if old else []
    if old and is_refused(store, old["tool"]):
        refused_for = list(dict.fromkeys([*refused_for, *(t for t, _ in old["asked"])]))
    elif old:
        if ticket not in [t for t, _ in old["asked"]]:
            old["asked"].append([ticket, role])
            _save(store, old)
        return old, False
    if is_refused(store, tool) or ticket in refused_for:
        raise ValueError(f"a person refused the project tool {tool.name}; go on without it")
    request = {"tool": tool, "why": new["why"], "asked": [[ticket, role]], "refused_for": refused_for,
               "at": dt.datetime.now(dt.timezone.utc).isoformat()}
    _save(store, request)
    return request, True


# ------------------------------------------------------------------ the tickets
def waits(t) -> list[str]:
    """The tools a ticket is held for."""
    names = t.meta.get(WAITS)
    return [str(n) for n in names] if t.status == "needs_human" and isinstance(names, list) else []


def _named(names: list[str]) -> str:
    return f"the project tool{'s' if len(names) > 1 else ''} {', '.join(names)}"


def questions(result: dict) -> list[str]:
    """What a run that waits for a tool asked besides; only a run that ended with `needs_human` asks."""
    asked = result.get("questions") if result.get("status") == "needs_human" else None
    return [str(q) for q in (asked if isinstance(asked, list) else [asked]) if q]


def hold_reason(names: list[str], asked: list[str]) -> str:
    """It never starts like the reason of a plain question: an answer would send the ticket on without the tool."""
    also = f". The next run also gets its questions: {'; '.join(asked)}" if asked else ""
    return f"needs {_named(names)}; koi goes on with it by itself once that is decided and built{also}"


def questions_note(tid: str, role: str, asked: list[str]) -> str:
    """The handoff that keeps the questions of a run that waits for a tool, however the ticket goes on."""
    return "\n".join([f"# {tid} · coordinator", f"## Questions of the {role} before the ticket waited for a project tool",
                      *(f"- {q}" for q in asked), "", "## What the builder should do", sent_back.OWNER_ANSWERS])


def asked_by(request: dict) -> str:
    return "asked by " + ", ".join(f"{role} on {ticket}" for ticket, role in request["asked"])


def back_note(tid: str, there: list[str], without: list[str]) -> str:
    """The handoff for the next run of a ticket that waited."""
    lines = [f"# {tid} · coordinator", "## The project tools this ticket waited for"]
    if there:
        lines.append(f"- You can use {_named(there)} now.")
    if without:
        lines.append(f"- You do not get {_named(without)}: a person decided against it. Go on without it and do not ask for "
                     "it again; say in handoff.md what could not be done.")
    return "\n".join(lines) + "\n"
