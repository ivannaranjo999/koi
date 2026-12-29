"""Data paths a person decides on once: koi's own proposal (`A1`) and paths agents asked for (`R1`, `R2`, ...).

Kept in the project Store under one key, so it is shared by the supervisor, the CLI and the dashboard container
(which cannot see host paths: sizes are measured here, on the host, before they are stored). Nothing here blocks a
ticket. The slow parts (`datadetect.detect`, `measure`) never touch the Store, so the engine runs them
on a worker thread (`HousekeepingMixin.data_tick`).
"""
from __future__ import annotations

import json
import os
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any, Iterable, Iterator

from koi import datadetect, mounts, paths, settings, textfmt

KEY = "data_mounts"
TICKET = "DATA"  # pseudo ticket id of these rows in Needs you
PROPOSAL = "A1"
MAX_PER_RUN = 10
MAX_PATH = 500
MAX_WHY = 300


# ------------------------------------------------------------------ state
def _shape(raw: Any) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    out: dict[str, Any] = {k: bool(raw.get(k)) for k in ("decided", "dismissed", "proposal_notified")}
    for k in ("requests", "proposal"):
        out[k] = [x for x in raw.get(k) or [] if isinstance(x, dict)]
    out["skipped"] = list(raw.get("skipped") or [])
    out["last_notified"] = raw.get("last_notified")
    out["from_requests"] = raw.get("from_requests")  # runner.mounts as allowed requests left it (see `undecided`)
    return out


def load(store) -> dict[str, Any]:
    try:
        return _shape(json.loads(store.get(KEY) or "{}"))
    except ValueError:
        return _shape(None)


def save(store, state: dict[str, Any]) -> None:
    store.set(KEY, json.dumps(state))


@contextmanager
def _change(store) -> Iterator[dict[str, Any]]:
    """Read, change and save in one database transaction: the CLI and the supervisor may both write."""
    store.db.execute("BEGIN IMMEDIATE")
    try:
        state = load(store)
        yield state
        save(store, state)  # commits
    except BaseException:
        store.db.rollback()
        raise


# ------------------------------------------------------------------ paths
def _host(text: str, repo: Path) -> Path:
    p = Path(text).expanduser()
    return Path(os.path.abspath(p if p.is_absolute() else repo / p))


def _real(text: str, repo: Path) -> Path:
    return _host(text, repo).resolve()


def _stored(text: str, repo: Path) -> str:
    """How a path is written in the config: relative inside the repo, else absolute."""
    p = _host(text, repo)
    for q in (p, p.resolve()):
        if repo in q.parents:
            rel = q.relative_to(repo).as_posix()
            return f"./{rel}" if rel.startswith("~") else rel
    return str(p)


def _under(path: Path, roots: Iterable[Path]) -> bool:
    return any(path == r or r in path.parents for r in roots)


def _mounted(cfg) -> list[Path]:
    return [m.host.resolve() for m in mounts.normalize(cfg.runner.mounts, cfg.repo)]


def _known(cfg, state: dict, real: Path) -> bool:
    """Already available, already asked or already answered."""
    repo = Path(cfg.repo).resolve()
    answered = {_real(p, repo) for p in [*state["skipped"], *(r["path"] for r in state["requests"])]}
    offered = [_real(c["path"], repo) for c in state["proposal"]] if undecided(cfg, state) else []
    return real in answered or _under(real, [*_mounted(cfg), *offered])


# ------------------------------------------------------------------ koi's proposal
def undecided(cfg, state: dict) -> bool:
    """Nobody chose `runner.mounts` yet. A value written only by allowed requests does not count as a choice."""
    return not state["decided"] and not state["dismissed"] and cfg.runner.mounts in (None, state["from_requests"])


def needs_proposal(cfg, state: dict) -> bool:
    """A stored proposal is never replaced, so the numbers a person saw stay valid until they answer."""
    return undecided(cfg, state) and not state["proposal"]


def save_proposal(cfg, store, found: Iterable[datadetect.Candidate]) -> bool:
    repo = Path(cfg.repo).resolve()
    with _change(store) as state:
        if not needs_proposal(cfg, state):
            return False
        state["proposal"] = [asdict(c) for c in found if not _known(cfg, state, _real(c.path, repo))]
        return bool(state["proposal"])


# ------------------------------------------------------------------ requests by agents
def wanted(cfg, state: dict, raw: Any) -> list[dict[str, str]]:
    """The usable, not yet known entries of a run's `data_paths` (no walking of folders). Never raises on bad input."""
    repo = Path(cfg.repo).resolve()
    out: dict[Path, dict[str, str]] = {}
    for e in raw if isinstance(raw, list) else []:
        text = e.get("path") if isinstance(e, dict) else e
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_PATH or not text.strip().isprintable():
            continue
        try:
            path = _stored(text.strip(), repo)
            real = _real(path, repo)
        except (OSError, RuntimeError, ValueError):  # `~nobody`, a link loop
            continue
        if _under(repo, [real]) or _under(real, [paths.home().resolve()]) or real in out or _known(cfg, state, real):
            continue
        why = e.get("why") if isinstance(e, dict) else None
        why = " ".join(why.split()) if isinstance(why, str) else ""
        out[real] = {"path": path, "why": "".join(c for c in why if c.isprintable())[:MAX_WHY]}
        if len(out) >= MAX_PER_RUN:
            break
    return list(out.values())


def measure(repo: Path, entries: list[dict[str, str]]) -> list[dict[str, Any]]:
    """The entries that exist and are not secret, with their size. Walks folders, so it can be slow."""
    out = []
    for e in entries:
        try:
            real = _real(e["path"], Path(repo).resolve())
            if (real.is_file() or real.is_dir()) and not mounts.is_secret(real):
                out.append({**e, "size": datadetect.size_of(real)})
        except (OSError, RuntimeError):
            continue
    return out


def add_requests(cfg, store, ticket_id: str, role: str, measured: list[dict[str, Any]], today: str) -> list[str]:
    """Store measured entries as open requests; returns the new ids."""
    repo = Path(cfg.repo).resolve()
    new: list[str] = []
    with _change(store) as state:
        for e in measured:
            if _known(cfg, state, _real(e["path"], repo)):
                continue
            rid = f"R{len(state['requests']) + 1}"  # requests are never removed, so ids stay unique
            state["requests"].append({"id": rid, "path": e["path"], "size": e["size"], "ticket": ticket_id,
                                      "role": role, "why": e["why"], "status": "open", "asked": today})
            new.append(rid)
    return new


# ------------------------------------------------------------------ Needs you
def commands(item_id: str) -> tuple[str, str]:
    """(allow, skip) as commands."""
    return f"koi approve {TICKET} {item_id}", f"koi delete todo {TICKET} {item_id}"


def items(cfg, state: dict) -> list[dict[str, Any]]:
    """Open rows for Needs you, shaped like human actions plus `kind` and `paths`. Never blocking."""
    out = []
    if undecided(cfg, state) and state["proposal"]:
        n = len(state["proposal"])
        out.append({"ticket": TICKET, "id": PROPOSAL, "kind": "proposal", "blocking": False, "status": "open",
                    "what": f"Choose data for agents ({n} path{'s' if n > 1 else ''} found)",
                    "why": "this project seems to use this data; agents work without it until you choose",
                    "how": f"koi describe todo {TICKET} {PROPOSAL}, then {commands(PROPOSAL)[0]} [--only 1,3] "
                           f"or {commands(PROPOSAL)[1]} (never ask again)", "command": commands(PROPOSAL)[0],
                    "paths": state["proposal"]})
    for r in state["requests"]:
        if r["status"] == "open":
            out.append({"ticket": TICKET, "id": r["id"], "kind": "request", "blocking": False, "status": "open",
                        "what": f"Allow agents to use {r['path']} ({textfmt.size_text(r['size'])})?",
                        "why": f"{r['ticket']} {r['role']}: {r['why'] or 'no reason given'}",
                        "how": "{} (allow) or {} (skip)".format(*commands(r["id"])), "command": commands(r["id"])[0],
                        "paths": [{"path": r["path"], "size": r["size"], "source": f"{r['ticket']} {r['role']}"}]})
    return out


def _item(cfg, state: dict, item_id: str) -> dict[str, Any]:
    for i in items(cfg, state):
        if i["id"] == item_id.upper():
            return i
    raise KeyError(f"no open item {item_id!r} on {TICKET}")


def allow(cfg, store, item_id: str, chosen: list[str] | None = None) -> list[str]:
    """Add an item's paths (for A1 optionally only `chosen`) to the project's `runner.mounts`; returns them.
    Raises KeyError for an unknown item and ValueError when nothing may be written."""
    repo = Path(cfg.repo).resolve()
    offered = [p["path"] for p in _item(cfg, load(store), item_id)["paths"]]
    picked = offered if chosen is None else list(chosen)
    unknown = [p for p in picked if p not in offered]
    if unknown:
        raise ValueError(f"not in {item_id.upper()}: {', '.join(unknown)}")
    for p in picked:  # may have changed since it was listed; checked before the transaction because it can be slow
        why = mounts.is_secret(_host(p, repo))
        if why:
            raise ValueError(f"{p} is refused: {why}")
    with _change(store) as state:
        item = _item(cfg, state, item_id)
        have = _mounted(cfg)
        value = list(cfg.runner.mounts or []) + [p for p in picked if not _under(_real(p, repo), have)]
        settings.set_value("project", cfg.name, "runner.mounts", value)
        if item["kind"] == "proposal":
            state["decided"] = True
            state["skipped"] += [p for p in offered if p not in picked]
        elif undecided(cfg, state):
            state["from_requests"] = value  # the proposal still waits for its own answer
        cfg.runner.mounts = value
        now = _mounted(cfg)
        for r in state["requests"]:
            if r["status"] == "open" and (r["id"] == item["id"] or _under(_real(r["path"], repo), now)):
                r["status"] = "allowed"
    return picked


def skip(cfg, store, item_id: str) -> None:
    """Say no, for good: these paths are never asked for again. Raises KeyError for an unknown item."""
    with _change(store) as state:
        item = _item(cfg, state, item_id)
        state["skipped"] += [p["path"] for p in item["paths"]]
        if item["kind"] == "proposal":
            state["dismissed"] = True
        for r in state["requests"]:
            if r["id"] == item["id"]:
                r["status"] = "skipped"


# ------------------------------------------------------------------ the checklist in project settings
def checklist(cfg, state: dict) -> list[dict[str, Any]]:
    """Every path koi knows for this project, once: `runner.mounts` (`on`), then proposed, asked for and skipped ones.
    Sizes come from the stored state (None = unknown), so this never looks at the paths themselves."""
    repo = Path(cfg.repo).resolve()
    seen: dict[Path, dict[str, Any]] = {}

    def add(path: str, **row: Any) -> None:
        real = _real(path, repo)
        if real not in seen:
            seen[real] = {"path": path, "mode": "snapshot", "on": False, "size": None, "source": "", **row}
        elif seen[real]["size"] is None and row.get("size") is not None:  # allowed earlier: keep what is known about it
            seen[real].update(size=row["size"], source=row["source"])

    for path, mode in mounts.entries(cfg.runner.mounts):
        add(path, mode=mode, on=True, state="allowed")
    skipped = {_real(p, repo) for p in state["skipped"]}
    for c in state["proposal"]:
        add(c["path"], size=c.get("size"), source=c.get("source") or "",
            state="skipped" if _real(c["path"], repo) in skipped else "proposed")
    for r in state["requests"]:
        add(r["path"], size=r.get("size"), source=f"{r['ticket']} {r['role']}",
            state={"open": "asked", "skipped": "skipped"}.get(r["status"], "removed"))
    for p in state["skipped"]:
        add(p, state="skipped")
    return list(seen.values())


def choose(cfg, store, raw: Any) -> list:
    """Save the whole list (`runner.mounts`) a person picked; returns it. This also answers koi's proposal, and every
    open request the list covers. Raises ValueError, with nothing written, for a malformed or refused entry."""
    repo = Path(cfg.repo).resolve()
    if raw is None:
        raise ValueError("runner.mounts: expected a list of paths or {path, mode}")
    had_rw = {_real(p, repo) for p, mode in mounts.entries(cfg.runner.mounts) if mode == "rw"}
    value: list = []
    seen: set[Path] = set()
    for path, mode in mounts.entries(raw):
        try:
            real = _real(path, repo)
            why = mounts.is_secret(_host(path, repo))
        except (OSError, RuntimeError, ValueError):
            raise ValueError(f"{path} is not a usable path") from None
        if not why and _under(repo, [real]):
            why = "it is or contains the project repo, which agents already have"
        if not why and _under(real, [paths.home().resolve()]):
            why = "it is koi's own folder"
        if why:
            raise ValueError(f"{path} is refused: {why}")
        if real in seen:
            raise ValueError(f"{path} is listed twice")
        if mode == "rw" and not cfg.runner.mounts_rw and real not in had_rw:
            raise ValueError(f"{path}: rw needs runner.mounts_rw: true for this project")
        seen.add(real)
        value.append(path if mode == "snapshot" else {"path": path, "mode": mode})
    with _change(store) as state:
        settings.set_value("project", cfg.name, "runner.mounts", value)
        cfg.runner.mounts = value
        now = _mounted(cfg)
        if state["proposal"] and not state["decided"] and not state["dismissed"]:
            state["skipped"] += [c["path"] for c in state["proposal"] if not _under(_real(c["path"], repo), now)]
        state["decided"] = True
        for r in state["requests"]:
            if r["status"] == "open" and _under(_real(r["path"], repo), now):
                r["status"] = "allowed"
    return value


# ------------------------------------------------------------------ notice
def due_notice(cfg, state: dict, today: str) -> str | None:
    """One text for every open item not told yet, at most once per day; marks them in `state`."""
    if state["last_notified"] == today:
        return None
    told = {r["id"] for r in state["requests"] if r.get("notified")}
    if state["proposal_notified"]:
        told.add(PROPOSAL)
    new = [i for i in items(cfg, state) if i["id"] not in told]
    if not new:
        return None
    ids = {i["id"] for i in new}
    for r in state["requests"]:
        if r["id"] in ids:
            r["notified"] = True
    state["proposal_notified"] = state["proposal_notified"] or PROPOSAL in ids
    state["last_notified"] = today
    lines = [f"- {i['id']} {i['what']}" + (f" {i['why']}" if i["kind"] == "request" else "") for i in new]
    return ("data for agents, your choice (nothing waits for it):\n" + "\n".join(lines)
            + "\nAnswer with `{}` (allow) or `{}` (skip).".format(*commands("ID")))


def take_notice(cfg, store, today: str) -> str | None:
    """`due_notice`, saved. Opens a transaction only when there is something to say."""
    if due_notice(cfg, load(store), today) is None:
        return None
    with _change(store) as state:
        return due_notice(cfg, state, today)
