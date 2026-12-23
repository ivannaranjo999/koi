"""Dashboard board views: overview, project, ticket cards and detail (T-351, moved verbatim from server.py)."""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import threading
import time
from http import HTTPStatus
from pathlib import Path
from koi.workflow import Workflow
from koi import __version__, activities, autoideas, config as config_mod, depgraph, gates, gitops, image_tools, lifecycle, ops, overhead, paths, pause as pause_mod, proof, queue, workflow as workflow_mod
from koi.board import Board, BrokenTicketError
from koi.store import Store
from koi.supervisor import requests_dir
from koi.web import common
from koi.web.api_gates import gate_row, waiting_counts
from koi.web.api_questions import question_rows, waiting_since
from koi.web.common import _now, ApiError, _iso_local, _part, read_state


DISK_TTL = 600  # seconds between walks of ~/.koi, however often the page polls


_disk_lock = threading.Lock()


_disk_cache: dict = {"home": None, "at": 0.0, "bytes": 0, "checked": None}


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
    """{"bytes", "checked"} for the whole koi home. Walked at most once per DISK_TTL (cached per home)."""
    home = str(paths.home())
    with _disk_lock:  # concurrent requests wait for one walk instead of starting their own
        now = _clock()
        if _disk_cache["home"] != home or now - _disk_cache["at"] >= DISK_TTL:
            _disk_cache.update(home=home, at=now, bytes=_tree_bytes(Path(home)), checked=_now().isoformat(timespec="seconds"))
        return {"bytes": _disk_cache["bytes"], "checked": _disk_cache["checked"]}


def run_row(r) -> dict:
    return {
        "id": r["id"], "ticket": r["ticket_id"], "role": r["role"], "model": r["model"], "status": r["status"],
        "outcome": r["outcome"], "started": _iso_local(r["started_at"]), "ended": _iso_local(r["ended_at"]),
        "cost": round(r["cost_usd"] or 0, 4), "turns": r["num_turns"], "summary": r["summary"],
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


def ticket_row(t, store: Store, active: dict, waiting: frozenset | set = frozenset(), split_summary: str | None = None,
               wf: Workflow | None = None, merge: dict | None = None, max_resolver: int = 0,
               work: dict | None = None) -> dict:
    run = active.get(t.id)
    return {"merge_stage": merge, "work": work, "resolver": overhead.ticket_resolver(store, t.id, max_resolver),
        "role_tag": role_tag(t, run, wf), "autogenerated": autoideas.is_autogenerated(t.title),
        "id": t.id, "title": t.title, "status": t.status, "role": t.role, "priority": t.priority, "kind": t.kind,
        "complexity": t.meta.get("complexity"), "risk": t.meta.get("risk"), "depends_on": t.depends_on, "branch": t.meta.get("branch"),
        "pr": t.meta.get("pr"), "updated": t.meta.get("updated"), "attempts": t.meta.get("attempts") or 0,
        "bounces": t.meta.get("bounces") or 0, "replans": t.meta.get("replans") or 0,
        "cost": round(store.cost_for_ticket(t.id), 4), "parent": t.meta.get("parent"),
        "run": run_row(run) if run else None, "waiting_to_plan": t.id in waiting,
        "waiting_since": waiting_since(t),
        "waits_ok": bool(gates.open_gate(t)),
        "human_actions": t.human_actions, "split_summary": split_summary,
        "proof": int(t.meta.get("proof") or 0),
        "no_proof": "" if t.meta.get("proof") else proof.shown_reason(t.meta, store.decisions(t.id, 200)),
    }


def _waiting_ids(cfg, tickets, active) -> set:
    return {t.id for t in ops.plan_queue(tickets, set(active), cfg.limits.plan_ahead, cfg.workflow)[1]}


COLUMN_LABELS = {k: v[0] for k, v in workflow_mod.LANES.items()}  # single source: workflow.LANES


def board_columns(cfg) -> list[dict]:
    """The dashboard's board columns: the workflow's stages, then needs_human and paused, then done."""
    ids = [s for s in cfg.workflow.ids if s != "done"]
    ids += [s for s in ("split", "needs_human", "paused", "done") if s not in ids]
    return [{"id": i, "title": workflow_mod.lane_label(i, cfg.workflow)} for i in ids]


def _paused_digest(cfg, store: Store, board: Board) -> dict | None:
    """The digest as a dict, only while koi is paused (by you or waiting for usage)."""
    try:
        until = store.get("paused_until")
        waiting = bool(until) and dt.datetime.fromisoformat(until) > dt.datetime.now(dt.timezone.utc)
        if store.get("paused") != "1" and not waiting:
            return None
        from dataclasses import asdict

        from koi import digest
        return asdict(digest.build(cfg, store, board))
    except Exception:
        return None


def project_summary(cfg: config_mod.Config, state: dict) -> dict:
    store = Store(cfg.db_path)
    board = Board.for_config(cfg)
    tickets = board.tickets()
    counts = {s: 0 for s in board.statuses}
    for t in tickets:
        counts[t.status] = counts.get(t.status, 0) + 1
    now = _now()
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month = day.replace(day=1)
    pstate = (state.get("projects") or {}).get(cfg.name) or {}
    sup_running = state.get("supervisor", {}).get("running")
    if not sup_running:
        pstate = {"state": "stopped", "detail": "koi is not running (koi up)"}
    elif not pstate:
        pstate = {"state": "disabled" if not cfg.enabled else "starting", "detail": ""}
    return {
        "digest": _paused_digest(cfg, store, board),
        "health": autoideas.cached_alerts(store),
        "name": cfg.name, "repo": str(cfg.repo), "billing": cfg.billing.mode, "billing_mode": cfg.billing.mode, "runner": cfg.runner.kind,
        "auto_merge": cfg.git.auto_merge, "enabled": cfg.enabled,
        "state": pstate.get("state"), "detail": pstate.get("detail"),
        "paused": store.get("paused") == "1", "max_parallel": cfg.billing.max_parallel, "paused_until": _iso_local(store.get("paused_until")),
        "waiting_to_plan": len(_waiting_ids(cfg, tickets, {r["ticket_id"] for r in store.active_runs()})),
        **waiting_counts(cfg, store, tickets),
        "counts": counts, "open": sum(v for k, v in counts.items() if k != "done"),
        "active": [run_row(r) for r in store.active_runs()],
        "cost_today": round(store.cost_since(day.isoformat()), 2),
        "cost_month": round(store.cost_since(month.isoformat()), 2),
    }


def overview() -> dict:
    state = read_state()
    projects = []
    for name in config_mod.projects():
        try:
            projects.append(project_summary(config_mod.load(name), state))
        except Exception as e:  # show broken projects instead of failing the page
            projects.append({"name": name, "state": "error", "detail": str(e), "counts": {}, "active": []})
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
    if not ops.gate_text(gi) or not (state.get("supervisor") or {}).get("running"):
        gi = None  # full capacity, no info or an old state.json: nothing to show
    try:
        ist = lifecycle.image_state(f"{lifecycle.AGENT_IMAGE_REPO}:latest")
    except Exception:
        ist = {"exists": False, "stale": False, "browser": False, "label_missing": False, "browser_unknown": False}
    miss = ist["exists"] and ist.get("missing_tools") or []
    needs_rebuild = ist["exists"] and (ist["stale"] or ist.get("label_missing") or bool(miss))
    image = {"stale": bool(needs_rebuild), "browser": ist["browser"],
             "warning": (lifecycle.STALE_IMAGE_TEXT if ist["stale"] else lifecycle.STALE_LABEL_TEXT if ist.get("label_missing")
                         else image_tools.missing_text(miss, image_tools.configured_tools(lifecycle.image_label(
                             f"{lifecycle.AGENT_IMAGE_REPO}:latest", key="koi.tools") or None))) if needs_rebuild else None,
             "missing_tools": miss}
    return {"version": __version__, "image": image, "supervisor": state.get("supervisor"), "usage": state.get("usage"),
            "gate": state.get("gate"), "gate_info": gi, "gate_line": ops.gate_text(gi, with_resume=False, with_setting=False, raw=True), "speed": speed,
            "projects": projects, "requests": results, "disk": disk_usage(),
            "pending_requests": len(list(requests_dir().glob("*.json"))) if requests_dir().exists() else 0}


def release_info(cfg, store: Store, board: Board) -> dict:
    """Done tickets merged since the last release, the last tag and the branches (read-only, no git writes)."""
    try:
        ids = json.loads(store.get("unreleased_tickets") or "[]")
    except json.JSONDecodeError:
        ids = []
    unreleased = []
    for tid in ids if isinstance(ids, list) else []:
        try:
            t = board.get(str(tid))
        except (KeyError, BrokenTicketError):
            continue
        if t.status == "done":
            unreleased.append({"id": t.id, "title": t.title})
    try:
        ref = f"refs/heads/{cfg.git.work_branch}"
        last = gitops.last_tag(cfg.repo, ref) or gitops.last_tag(cfg.repo)
        last_date = gitops.tag_date(cfg.repo, last) if last else None
    except Exception:  # no git here (dashboard container) or repo missing
        last, last_date = None, None
    try:
        decision = json.loads(store.get("release_last_decision") or "null")
    except json.JSONDecodeError:
        decision = None
    return {"unreleased": unreleased, "last_tag": last, "last_date": last_date,
            "blocked_since": store.get("release_blocked_since") or None,
            "max_wait_days": cfg.git.release_max_wait_days, "work_branch": cfg.git.work_branch,
            "release_branch": cfg.git.release_branch, "mode": cfg.git.release,
            "failed": store.get("release_failed_msg"),
            "decision": decision if isinstance(decision, dict) else None,
            "rules": {"mode": cfg.git.release, "release_every": cfg.git.release_every,
                      "debounce_minutes": cfg.git.release_debounce_minutes,
                      "ask_model": cfg.git.release_ask_model}}


def broken_row(b) -> dict:
    return {"file": b.file, "line": b.line, "error": b.error, "hint": b.hint, "text": b.describe()}


def project_detail(name: str) -> dict:
    cfg = common.load_project(name)
    store, board = Store(cfg.db_path), Board.for_config(cfg)
    active = {r["ticket_id"]: r for r in store.active_runs()}
    events = [{"ts": _iso_local(e["ts"]), "ticket": e["ticket_id"], "kind": e["kind"], "message": e["message"]}
              for e in store.events(40)]
    tickets = board.tickets()
    waiting = _waiting_ids(cfg, tickets, active)
    state = read_state()
    background = ((state.get("projects") or {}).get(name) or {}).get("background") or []
    alive = (state.get("supervisor") or {}).get("running")  # a stopped koi works on nothing
    work = activities.badges((queue.load(store) or {}).get("running")) if alive else {}
    rows = [ticket_row(t, store, active, waiting, board.split_summary(t, tickets), cfg.workflow,
                       merge_stage(t, store, background), cfg.limits.max_resolver_runs, work.get(t.id)) for t in tickets]
    return {"name": name, "release": release_info(cfg, store, board),
            "broken": [broken_row(b) for b in board.broken()],
            "columns": board_columns(cfg), "tickets": rows, "deps": depgraph.analyze(rows),
            "events": events, "runs": [run_row(r) for r in store.runs(limit=30)],
            "summary": board.summary_path.read_text() if board.summary_path.exists() else None}


def blocked_reason(text: str) -> str | None:
    """The reason of the LAST `needs human: ...` log line of a ticket, or None."""
    found = None
    for line in text.splitlines():
        m = re.match(r"\s*-\s+(?:\S+\s+\S+\s+)?(?:\S+:\s+)?needs human: (.*)", line)
        if m:
            found = m.group(1).strip()
    return found


def blocked_info(t) -> dict | None:
    if t.status != "needs_human":
        return None
    reason = blocked_reason(t.text()) or ""
    questions: list[str] = []
    m = re.match(r"\w+ has questions: (.*)", reason, re.S)
    if m:
        questions = [q.strip() for q in m.group(1).split("; ") if q.strip()]
    return {"reason": reason, "questions": questions, "return_to": t.meta.get("return_to")}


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
    warnings: list[str] = []
    # Each part degrades to an empty value and a warning: the dashboard may not see the repo (Docker mounts ~/.koi only).
    return {**ticket_row(t, store, active, waiting, board.split_summary(t, tickets), cfg.workflow,
                          max_resolver=cfg.limits.max_resolver_runs), "text": t.text(), "blocked": blocked_info(t),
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
            "warnings": warnings}
