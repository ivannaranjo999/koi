"""Dashboard board views: overview, project, ticket cards and detail (T-351, moved verbatim from server.py)."""

from __future__ import annotations

import json
import os
import threading
import time
from http import HTTPStatus
from pathlib import Path
from koi.workflow import Workflow
from koi import __version__, activities, autoideas, config as config_mod, depgraph, dropped, gates, glance, image_tools, lifecycle, needs, ops, overhead, paths, pause as pause_mod, proof, queue, queue_places, tool_offer, workflow as workflow_mod
from koi.board import CLOSED, Board, BrokenTicketError
from koi.store import Store
from koi.supervisor import requests_dir
from koi.web import api_closed, api_home, common
from koi.web.api_gates import gate_row
from koi.web.api_questions import question_rows, waiting_since
from koi.web.common import ApiError, _iso_local, _part, read_state


DISK_TTL = 600  # seconds between walks of ~/.koi, however often the page polls


_disk_lock = threading.Lock()


_disk_cache: dict = {"home": None, "at": 0.0, "bytes": 0}


_clock = time.monotonic  # indirection so tests can move time


def _tree_bytes(root: Path) -> int:
    """Apparent size of all regular files under `root`. Symlinks are not followed; unreadable entries are skipped."""
    total = 0
    stack = [str(root)]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def disk_usage() -> dict:
    """{"bytes"} for the whole koi home. Walked at most once per DISK_TTL (cached per home)."""
    home = str(paths.home())
    with _disk_lock:  # concurrent requests wait for one walk instead of starting their own
        now = _clock()
        if _disk_cache["home"] != home or now - _disk_cache["at"] >= DISK_TTL:
            _disk_cache.update(home=home, at=now, bytes=_tree_bytes(Path(home)))
        return {"bytes": _disk_cache["bytes"]}


def run_row(r) -> dict:
    return {
        "id": r["id"], "ticket": r["ticket_id"], "role": r["role"], "model": r["model"], "status": r["status"],
        "outcome": r["outcome"],
        "cost": round(r["cost_usd"] or 0, 4), "turns": r["num_turns"],
        "model_reason": r["model_reason"], "effort": r["effort"],
        "input_tokens": (r["input_tokens"] or 0) + (r["cache_read_tokens"] or 0), "output_tokens": r["output_tokens"],
    }


def role_tag(t, run, wf: Workflow | None = None) -> str | None:
    """The one role tag of a board card: `role · model` of the running run, else the role the column runs next
    (the engine's status→role mapping), else None (done, needs you, merging by a person...)."""
    if run and run["role"] == "command":  # a command stage has no AI: the `work` badge names it
        return None
    if run:
        return f"{run['role']} · {run['model']}"
    from koi.engine import role_for
    return role_for(t, wf)


MERGE_STAGE_LABELS = {"preparing": "preparing", "tests": "tests running", "resolver": "waiting for resolver",
                      "landing": "landing"}  # the dashboard's badge text (English only, see Map - Web)


def merge_stage(t, store: Store, background: list | None = None) -> dict | None:
    """Where a ready-to-merge ticket is in the merge queue, or None for other tickets (no AI, read only).

    `background` is the engine's state.json list (kind rules | merge | hotfix | landing per ticket); a parked
    merge is the `merge_parked:<id>` key. `no_ai` is True while no AI resolver or programmer took part."""
    if t.status != "ready_to_merge":
        return None
    kind = next((b.get("kind") for b in background or [] if b.get("ticket") == t.id), None)
    if store.get(f"merge_parked:{t.id}"):
        stage = "resolver"
    elif kind == "landing":
        stage = "landing"
    elif kind in ("merge", "hotfix"):
        stage = "tests"
    else:  # queued for a free merge slot, resolving conflicts with the rule commands, or being prepared
        stage = "preparing"
    return {"stage": stage, "label": MERGE_STAGE_LABELS[stage],
            "no_ai": stage != "resolver" and not store.ai_merged(t.id)}


_SAYS_IT = ("needs_human", "paused", "split", *CLOSED)  # these stages say themselves why nothing runs


def _now(store: Store, state: dict) -> tuple[dict, dict]:
    """(work without AI, what it waits for) per ticket id, from the saved queue. A stopped koi does neither."""
    if not (state.get("supervisor") or {}).get("running"):
        return {}, {}
    snap = queue.load(store)
    return activities.badges((snap or {}).get("running")), queue_places.waits(snap)


def ticket_row(t, store: Store, active: dict, waiting: frozenset | set = frozenset(), split_summary: str | None = None,
               wf: Workflow | None = None, merge: dict | None = None, max_resolver: int = 0,
               work: dict | None = None, wait: dict | None = None) -> dict:
    run = active.get(t.id)
    if run or work or gates.open_gate(t) or t.status in _SAYS_IT:
        wait = None
    return {"merge_stage": merge, "work": work, "wait": wait, "resolver": overhead.ticket_resolver(store, t.id, max_resolver),
        "role_tag": role_tag(t, run, wf), "autogenerated": autoideas.is_autogenerated(t.title),
        "id": t.id, "title": t.title, "status": t.status, "priority": t.priority, "kind": t.kind,
        "complexity": t.meta.get("complexity"), "risk": t.meta.get("risk"), "depends_on": t.depends_on, "branch": t.meta.get("branch"),
        "pr": t.meta.get("pr"), "replans": t.meta.get("replans") or 0,
        "cost": round(store.cost_for_ticket(t.id), 4), "parent": t.meta.get("parent"),
        "run": run_row(run) if run else None, "waiting_to_plan": t.id in waiting,
        "waiting_since": waiting_since(t),
        "waits_ok": bool(gates.open_gate(t)),
        "split_summary": split_summary,
        "dropped_reason": dropped.reason(t) if t.status == dropped.DROPPED else "",
        "proof": int(t.meta.get("proof") or 0),
        "no_proof": "" if t.meta.get("proof") else proof.shown_reason(t.meta, store.decisions(t.id, 200)),
    }


def _waiting_ids(cfg, tickets, active) -> set:
    return {t.id for t in ops.plan_queue(tickets, set(active), cfg.limits.plan_ahead, cfg.workflow,
                                         ops.planning_credit(cfg, tickets))[1]}


def board_columns(cfg) -> list[dict]:
    """The dashboard's board columns: the workflow's stages, then needs_human and paused, then done, which also
    holds the dropped tickets (`api_closed`)."""
    ids = [s for s in cfg.workflow.ids if s != "done"]
    ids += [s for s in ("split", "needs_human", "paused", "done") if s not in ids]
    return [{"id": i, "title": workflow_mod.lane_label(i, cfg.workflow)} for i in ids]


def project_summary(cfg: config_mod.Config, state: dict) -> dict:
    store = Store(cfg.db_path)
    pstate = (state.get("projects") or {}).get(cfg.name) or {}
    sup_running = state.get("supervisor", {}).get("running")
    if not sup_running:
        pstate = {"state": "stopped", "detail": "koi is not running (koi up)"}
    elif not pstate:
        pstate = {"state": "disabled" if not cfg.enabled else "starting", "detail": ""}
    return {
        "health": [glance.alert(a) for a in autoideas.cached_alerts(store)],
        "name": cfg.name, "billing": cfg.billing.mode, "billing_mode": cfg.billing.mode, "runner": cfg.runner.kind,
        "auto_merge": cfg.git.auto_merge,
        "state": pstate.get("state"), "detail": pstate.get("detail"),
        "paused": store.get("paused") == "1", "max_parallel": cfg.billing.max_parallel, "paused_until": _iso_local(store.get("paused_until")),
        "active": [run_row(r) for r in store.active_runs()],
    }


def overview() -> dict:
    state = read_state()
    projects = []
    for name in config_mod.projects():
        try:
            projects.append(project_summary(config_mod.load(name), state))
        except Exception as e:  # show broken projects instead of failing the page
            projects.append({"name": name, "state": "error", "detail": str(e), "active": []})
    done_dir = requests_dir() / "done"
    results = []
    if done_dir.exists():
        for f in sorted(done_dir.glob("*.json"))[-5:]:
            try:
                results.append(json.loads(f.read_text()))
            except (OSError, json.JSONDecodeError):
                pass
    gi = state.get("gate_info") if isinstance(state.get("gate_info"), dict) else None
    speed = None
    if (state.get("supervisor") or {}).get("running"):  # T-299: one sentence on speed, always (old state.json too)
        sp = state.get("speed") if isinstance(state.get("speed"), dict) else {}
        sup = state.get("supervisor") or {}
        mx = sum(p.get("max_parallel") or 0 for p in projects) or None  # old state.json: every project's ceiling
        if mx and sup.get("max_agents_total"):
            mx = min(mx, sup["max_agents_total"])
        mx = sp.get("max") or mx or (gi or {}).get("max")
        run = sp.get("running") if "running" in sp else sum(len(p.get("active") or []) for p in projects)
        speed = ops.speed_info(gi, running=run, mx=mx, paused=bool(sp.get("paused")) or (
            bool(projects) and all(p.get("paused") for p in projects)), same_file=sp.get("same_file") or 0,
            uncapped=sp.get("uncapped"), pause=pause_mod.overview_pause(sp, projects), ready=sp.get("ready"),
            held=sp.get("held"), windows=sp.get("windows"), raw=True)
    try:
        ist = lifecycle.image_state(f"{lifecycle.AGENT_IMAGE_REPO}:latest")
    except Exception:
        ist = {"exists": False, "stale": False, "browser": False, "label_missing": False, "browser_unknown": False}
    miss = ist["exists"] and ist.get("missing_tools") or []
    needs_rebuild = ist["exists"] and (ist["stale"] or ist.get("label_missing") or bool(miss))
    image = {"warning": (lifecycle.STALE_IMAGE_TEXT if ist["stale"] else lifecycle.STALE_LABEL_TEXT if ist.get("label_missing")
                         else image_tools.missing_text(miss, image_tools.configured_tools(lifecycle.image_label(
                             f"{lifecycle.AGENT_IMAGE_REPO}:latest", key="koi.tools") or None))) if needs_rebuild else None}
    return {"version": __version__, "image": image, "supervisor": state.get("supervisor"), "usage": state.get("usage"),
            "gate": state.get("gate"), "speed": speed,
            "projects": projects, "requests": results, "disk": disk_usage(), "ai_tools": tool_offer.offer(state)}


def broken_row(b) -> dict:
    return {"file": b.file, "line": b.line, "error": b.error, "hint": b.hint, "text": b.describe()}


def project_detail(name: str) -> dict:
    cfg = common.load_project(name)
    store, board = Store(cfg.db_path), Board.for_config(cfg)
    active = {r["ticket_id"]: r for r in store.active_runs()}
    tickets = board.tickets()
    waiting = _waiting_ids(cfg, tickets, active)
    state = read_state()
    background = ((state.get("projects") or {}).get(name) or {}).get("background") or []
    work, waits = _now(store, state)
    rows = [ticket_row(t, store, active, waiting, board.split_summary(t, tickets), cfg.workflow,
                       merge_stage(t, store, background), cfg.limits.max_resolver_runs, work.get(t.id), waits.get(t.id))
            for t in tickets if t.status not in CLOSED]
    return {"name": name, "broken": [broken_row(b) for b in board.broken()],
            "columns": board_columns(cfg), "tickets": rows, "closed": api_closed.summary(tickets),
            "deps": depgraph.analyze([api_closed.graph_row(t) for t in tickets]),
            "done_today": api_home.done_today(name, tickets)}


def closed_page(name: str, query: dict) -> dict:
    """One page of the board's Done column as cards; `query` holds the raw offset, limit and auto of the address."""
    cfg = common.load_project(name)
    store = Store(cfg.db_path)
    out = api_closed.page(Board.for_config(cfg).tickets(), **api_closed.arguments(query))
    return {**out, "tickets": [ticket_row(t, store, {}, wf=cfg.workflow, max_resolver=cfg.limits.max_resolver_runs)
                               for t in out["tickets"]]}


def blocked_reason(text: str) -> str | None:
    """Why the ticket was handed to a person the last time (`needs.held`), or None."""
    return needs.held(text)[0]


def blocked_info(t) -> dict | None:
    if t.status != "needs_human":
        return None
    reason = blocked_reason(t.text()) or ""
    return {"reason": reason, "questions": needs.asked(reason), "return_to": t.meta.get("return_to")}


def ticket_detail(name: str, tid: str) -> dict:
    cfg = common.load_project(name)
    store, board = Store(cfg.db_path), Board.for_config(cfg)
    try:
        t = board.get(tid)
    except KeyError:
        raise ApiError(HTTPStatus.NOT_FOUND, "no such ticket")
    except BrokenTicketError as e:
        raise ApiError(HTTPStatus.UNPROCESSABLE_ENTITY, f"{e}. Fix: {e.hint}.")
    active = {r["ticket_id"]: r for r in store.active_runs()}
    tickets = board.tickets()
    waiting = _waiting_ids(cfg, tickets, active)
    work, waits = _now(store, read_state())
    warnings: list[str] = []
    # Each part degrades to an empty value and a warning: the dashboard may not see the repo (Docker mounts ~/.koi only).
    return {**ticket_row(t, store, active, waiting, board.split_summary(t, tickets), cfg.workflow,
                          max_resolver=cfg.limits.max_resolver_runs, work=work.get(t.id), wait=waits.get(t.id)), "text": t.text(), "blocked": blocked_info(t),
            "questions": _part(warnings, "questions", lambda: question_rows(name, t), []),
            "gate": _part(warnings, "gate", lambda: gate_row(name, t), None),
            **({"requested_by": t.requested_by} if t.requested_by else {}),  # key only when set (T-142)
            "shares_with": _part(warnings, "shared-file hints", lambda: ops.shares_with(cfg.repo, tickets, t, cfg.workflow), {}),
            "handoffs": _part(warnings, "handoffs", lambda: [{"name": h.name, "text": h.read_text()} for h in board.handoffs(t.id)], []),
            "runs": _part(warnings, "runs", lambda: [run_row(r) for r in store.runs(t.id, 50)], []),
            "resolutions": _part(warnings, "merge conflicts", lambda: [
                {"kind": r["kind"], "cost": round(r["cost"], 4), "files": r["files"],
                 "ts": _iso_local(r["ts"]), "text": ops.resolution_text(r)}
                for r in store.resolutions(ticket_id=t.id) if r["kind"] != "none"], []),
            "decisions": _part(warnings, "decisions", lambda: [
                {**d, "ts": _iso_local(d["ts"]), "text": ops.decision_text(d, ticket=False, raw=True),
                 "timing": ops.merge_timing_text(d)} for d in store.decisions(t.id, 20)], []),
            "open_parts": [p.id for p in dropped.open_parts(t, tickets)],  # what Drop asks about
            **({"dropped": dropped.sentence(t)} if t.status == dropped.DROPPED else {}),
            "warnings": warnings}
