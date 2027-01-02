"""Dashboard activity views: the steps only a person can take, and the transcript and screenshots of a run."""

from __future__ import annotations

from http import HTTPStatus
from pathlib import Path
from koi import ci_results, human_actions, image_need, config as config_mod, feed, needs, ops, rule_proposals, run_load, run_signals, run_warnings, streamfile, tool_approval, tool_update
from koi.board import Board, normalize_id
from koi.store import Store
from koi.transcript import render
from koi.web import common
from koi.web.common import _text, ApiError
from koi.web.api_board import run_row
from koi.web.api_data import data_rows
from koi.web.api_needs import Marks


def actions_view() -> dict:
    """Open human actions, tickets that depend on a dropped one (`kind: dropped`) and project tools (`kind: project_tools`)
    across all projects, what
    blocks most first (stable: projects, then ticket order), then a failed tool update (`kind: tools`), missing language versions (`kind: image`), proposed house
    rules (`kind: rule`), failing tests on the git host (`kind: tests`) and the DATA rows (`kind: data`), which never block."""
    out, data = [], []
    for name in config_mod.projects():
        try:
            cfg = common.load_project(name)
            tickets = Board.for_config(cfg).tickets()
            marks = Marks(cfg, tickets)
            for t in tickets:
                for a in needs.open_actions(t):
                    row = {"project": name, "ticket": t.id, "title": t.title, **a,
                           **({"can_apply": human_actions.can_apply(a)} if a.get("setting") else {})}
                    out.append(marks.add(row, "action", t.id, str(a["id"])))
            out += [marks.add({"project": name, "ticket": n.ticket, "title": n.title, "kind": "dropped", "id": n.id,
                               "what": n.text, "blocking": True}, "dropped", n.ticket, n.id)
                    for n in needs.dropped_deps(cfg, tickets)]
            data += [{**f, "project": name, "ticket": tool_update.TICKET, "title": "Agent tools", "kind": "tools"}
                     for f in tool_update.failures(cfg)]
            data += [{**i, "project": name, "ticket": image_need.TICKET, "title": "Language versions", "kind": "image"}
                     for i in image_need.items(cfg)]
            out += [marks.add({**i, "project": name, "ticket": tool_approval.TICKET, "title": "Project tools"},
                              tool_approval.KIND, tool_approval.TICKET, i["id"])
                    for i in tool_approval.items(cfg, Store(cfg.db_path))]
            if tests := ci_results.item(Store(cfg.db_path)):
                data.append({**tests, "project": name, "ticket": ci_results.TICKET, "title": "Tests on the git host"})
            data += [{**p, "project": name, "ticket": rule_proposals.TICKET, "kind": "rule"}
                     for p in rule_proposals.todo_rows(cfg, Store(cfg.db_path))]
        except Exception:
            pass  # an unreadable board must not hide the data rows (or the other projects)
        try:
            data += data_rows(name)
        except Exception:
            continue
    out.sort(key=lambda a: (a["rank"], not a.get("blocking")))
    return {"actions": out + [Marks().add(d, "fetch" if d.get("item") == "fetch" else d["kind"]) for d in data]}


def resolve_action(ticket: str, action: str, body: dict, apply: bool = False) -> dict:
    """Mark one open human action done (`apply`: write its setting first). `project` is needed: ticket ids
    repeat across projects."""
    cfg = common.load_project(_text(body, "project"))
    board = Board.for_config(cfg)
    try:
        if ticket.upper() == tool_update.TICKET and not apply:
            tool_update.dismiss(cfg)
            return {"ok": True, "message": "dismissed; the image was not changed"}
        if ticket.upper() == image_need.TICKET and not apply:
            image_need.dismiss(cfg)
            return {"ok": True, "message": image_need.DISMISSED}
        if ticket.upper() == tool_approval.TICKET:  # the id stands for the steps that were on the page
            decide = tool_approval.approve if apply else tool_approval.dismiss
            return {"ok": True, "message": decide(cfg, Store(cfg.db_path), action)}
        if ticket.upper() == ci_results.TICKET and not apply:
            if not ci_results.dismiss(Store(cfg.db_path)):
                raise KeyError("these tests no longer fail")
            return {"ok": True, "message": ci_results.dismissed_text()}
        if ticket.upper() == rule_proposals.TICKET:
            store = Store(cfg.db_path)
            if apply:
                p = rule_proposals.accept(cfg, store, action)
                return {"ok": True, "message": f"added the house rule {p['id']}"}
            p = rule_proposals.dismiss(store, action)
            return {"ok": True, "message": f"dismissed {p['id']}; koi will not ask for it again"}
        msg = ops.resolve_human_action(board, normalize_id(ticket), action, apply=apply)
    except ValueError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e))
    except KeyError as e:
        raise ApiError(HTTPStatus.NOT_FOUND, str(e.args[0]) if e.args else "no such ticket or action")
    return {"ok": True, "message": msg}


def _run_stream(name: str, run_id: int) -> tuple:
    """(run, its stream.jsonl); only of a run inside the project's own runs folder."""
    cfg = common.load_project(name)
    r = Store(cfg.db_path).run(run_id)
    if not r:
        raise ApiError(HTTPStatus.NOT_FOUND, "no such run")
    path = Path(r["workdir"] or "") / "out" / "stream.jsonl"
    if any(cfg.runs_dir.resolve() not in p.resolve().parents for p in (path, streamfile.packed(path))):
        raise ApiError(HTTPStatus.FORBIDDEN, "run outside the project")
    return r, path


FEED_ITEMS = 400  # the newest lines of the live view; the raw view and `koi logs` go further back


def run_feed(name: str, run_id: int) -> dict:
    """The run as plain sentences (`koi.feed`), newest last, with its phase and facts, and what it did so far
    (`koi.run_signals`); `load` = CPU and memory of its container when the supervisor read them in the last minute, `warnings` = why it may be stuck (`koi.run_warnings`)."""
    r, path = _run_stream(name, run_id)
    running = r["status"] == "running"
    shown = feed.read(path, running, r["role"])
    earlier = max(0, len(shown.items) - FEED_ITEMS)
    load = run_load.text(common.read_state(), name, run_id) if running else ""
    return {**feed.summary(r, shown), **({"load": load} if load else {}), "running": running,
            "warnings": run_warnings.of_run(run_warnings.saved(Store(common.load_project(name).db_path)), run_id) if running else [],
            "items": [i.row() for i in shown.items[-FEED_ITEMS:]],
            "note": feed.note(shown, run_id, earlier), "signals": run_signals.signals(shown, r["max_turns"])}


def transcript(name: str, run_id: int) -> dict:
    r, path = _run_stream(name, run_id)
    text = render(path)
    return {"run": run_row(r), "running": r["status"] == "running", "text": text[-60000:]}


SHOT_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


MAX_SHOTS = 20


def _shots_dir(name: str, run_id: int) -> Path | None:
    """`out/shots/` of a run, or None when the run, its dir or the containment check fails."""
    cfg = common.load_project(name)
    try:
        r = Store(cfg.db_path).run(run_id)
    except Exception:
        return None
    if not r or not r["workdir"]:
        return None
    d = Path(r["workdir"]) / "out" / "shots"
    try:
        if cfg.runs_dir.resolve() not in d.resolve().parents or not d.is_dir():
            return None
    except OSError:
        return None
    return d


def shots(name: str, run_id: int) -> dict:
    d = _shots_dir(name, run_id)
    files = []
    if d:
        files = sorted(f.name for f in d.iterdir()
                       if f.suffix.lower() in SHOT_TYPES and f.is_file() and not f.is_symlink())[:MAX_SHOTS]
    return {"files": files}


def shot_file(name: str, run_id: int, file: str) -> tuple[bytes, str]:
    ext = Path(file).suffix.lower()
    if not file or file != Path(file).name or file.startswith(".") or "\\" in file or "\0" in file or ext not in SHOT_TYPES:
        raise ApiError(HTTPStatus.NOT_FOUND, "not found")
    d = _shots_dir(name, run_id)
    f = d / file if d else None
    if not f or f.is_symlink() or not f.is_file() or d.resolve() not in f.resolve().parents:
        raise ApiError(HTTPStatus.NOT_FOUND, "not found")
    return f.read_bytes(), SHOT_TYPES[ext]
