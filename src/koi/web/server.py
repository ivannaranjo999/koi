"""koi dashboard: a small JSON API plus one static page. Standard library only.

Reads ~/.koi directly (board files, SQLite, run transcripts, state.json written by the supervisor).
Actions that only touch ~/.koi (ideas, pause/resume, retry) happen here. Actions that need the
host (new projects, stopping containers) are queued as requests for the supervisor.

Security: meant to listen on localhost only. Every POST must carry the per-start token that is
embedded in the page (X-Koi-Token), so other sites in your browser can't drive it.
"""

from __future__ import annotations

import datetime as dt
import difflib
import hmac
import json
import os
import re
import secrets
import sys
import threading
import time
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from koi.web import assets
from koi.workflow import Workflow
from koi import __version__, autoideas, executors, lifecycle, coauthor, devices, lan as lan_mod, human_actions, config as config_mod, prompts, workflow as workflow_mod, depgraph, detect as detect_mod, gitops, modelstats, overhead, ops, paths, settings as settings_mod, mcp as mcp_mod, mcp_cli, skills as skills_mod, yamledit
from koi.board import Board, BrokenTicketError, normalize_id, normalize_kind
from koi.store import Store
from koi.supervisor import requests_dir, state_path, submit_request
from koi.transcript import render

STATIC = Path(__file__).resolve().parent / "static"
MAX_BODY = 64 * 1024
ALLOWED_HOSTS = {"localhost", "127.0.0.1", "::1"}  # blocks DNS-rebinding pages from reading the API


class ApiError(Exception):
    def __init__(self, status: int, message: str, errors: list[str] | None = None):
        super().__init__(message)
        self.status = status
        self.errors = errors


# ------------------------------------------------------------------ data layer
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


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _pid_alive(pid) -> bool:
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def read_state() -> dict:
    try:
        data = json.loads(state_path().read_text())
    except (OSError, json.JSONDecodeError):
        return {"supervisor": {"running": False}, "projects": {}}
    sup = data.get("supervisor") or {}
    try:
        fresh = _now() - dt.datetime.fromisoformat(sup.get("updated")) < dt.timedelta(seconds=60)
    except (TypeError, ValueError):
        fresh = False
    running = bool(sup.get("running"))
    sup["running"] = running and fresh
    if running and not fresh and _pid_alive(sup.get("pid")):
        sup["running"] = sup["busy"] = True  # alive but silent for a while (a long step): busy, not stopped
    data["supervisor"] = sup
    return data


def load_project(name: str) -> config_mod.Config:
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", name or ""):
        raise ApiError(HTTPStatus.NOT_FOUND, "no such project")
    if not config_mod.exists(name):
        raise ApiError(HTTPStatus.NOT_FOUND, "no such project")
    return config_mod.load(name)


def _iso_local(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return dt.datetime.fromisoformat(value).astimezone().isoformat(timespec="seconds")
    except ValueError:
        return value


def run_row(r) -> dict:
    return {
        "id": r["id"], "ticket": r["ticket_id"], "role": r["role"], "model": r["model"], "status": r["status"],
        "outcome": r["outcome"], "started": _iso_local(r["started_at"]), "ended": _iso_local(r["ended_at"]),
        "cost": round(r["cost_usd"] or 0, 4), "turns": r["num_turns"], "summary": r["summary"],
        "model_reason": r["model_reason"],
        "input_tokens": (r["input_tokens"] or 0) + (r["cache_read_tokens"] or 0), "output_tokens": r["output_tokens"],
    }


def role_tag(t, run, wf: Workflow | None = None) -> str | None:
    """The one role tag of a board card: `role · model` of the running run, else the role the column runs next
    (the engine's status→role mapping), else None (done, needs you, merging by a person...)."""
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
               wf: Workflow | None = None, merge: dict | None = None, max_resolver: int = 0) -> dict:
    run = active.get(t.id)
    return {"merge_stage": merge, "resolver": overhead.ticket_resolver(store, t.id, max_resolver),
        "role_tag": role_tag(t, run, wf), "autogenerated": autoideas.is_autogenerated(t.title),
        "id": t.id, "title": t.title, "status": t.status, "role": t.role, "priority": t.priority, "kind": t.kind,
        "complexity": t.meta.get("complexity"), "risk": t.meta.get("risk"), "depends_on": t.depends_on, "branch": t.meta.get("branch"),
        "pr": t.meta.get("pr"), "updated": t.meta.get("updated"), "attempts": t.meta.get("attempts") or 0,
        "bounces": t.meta.get("bounces") or 0, "replans": t.meta.get("replans") or 0,
        "cost": round(store.cost_for_ticket(t.id), 4), "parent": t.meta.get("parent"),
        "run": run_row(run) if run else None, "waiting_to_plan": t.id in waiting,
        "human_actions": t.human_actions, "split_summary": split_summary,
    }


def _waiting_ids(cfg, tickets, active) -> set:
    return {t.id for t in ops.plan_queue(tickets, set(active), cfg.limits.plan_ahead)[1]}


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
        "counts": counts, "open": sum(v for k, v in counts.items() if k != "done"),
        "active": [run_row(r) for r in store.active_runs()],
        "cost_today": round(store.cost_since(day.isoformat()), 2),
        "cost_month": round(store.cost_since(month.isoformat()), 2),
    }


def _overview_pause(sp: dict, projects: list[dict]) -> dict | None:
    """The shared pause (T-365): the supervisor's own record, else (old state.json) built from every project's
    `paused_until`; a project paused by you has no `paused_until`, so that case stays with `speed.paused`."""
    if isinstance(sp.get("pause"), dict):
        return sp["pause"]
    now = dt.datetime.now(dt.timezone.utc)
    try:
        ends = [dt.datetime.fromisoformat(p.get("paused_until") or "") for p in projects]
    except ValueError:
        return None
    if projects and all(e > now for e in ends) and not all(p.get("paused") for p in projects):
        return {"by": "usage_pause", "cause": "usage_pause", "until": min(ends).isoformat(), "numbers": ""}
    return None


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
            uncapped=sp.get("uncapped"), pause=_overview_pause(sp, projects), ready=sp.get("ready"))
    if not ops.gate_text(gi) or not (state.get("supervisor") or {}).get("running"):
        gi = None  # full capacity, no info or an old state.json: nothing to show
    try:
        ist = lifecycle.image_state(f"{lifecycle.AGENT_IMAGE_REPO}:latest")
    except Exception:
        ist = {"exists": False, "stale": False, "browser": False, "label_missing": False, "browser_unknown": False}
    needs_rebuild = ist["exists"] and (ist["stale"] or ist.get("label_missing"))
    image = {"stale": bool(needs_rebuild), "browser": ist["browser"],
             "warning": (lifecycle.STALE_IMAGE_TEXT if ist["stale"] else lifecycle.STALE_LABEL_TEXT) if needs_rebuild else None}
    return {"version": __version__, "image": image, "supervisor": state.get("supervisor"), "usage": state.get("usage"),
            "gate": state.get("gate"), "gate_info": gi, "gate_line": ops.gate_text(gi, with_resume=False, with_setting=False), "speed": speed,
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
    return {"file": b.file, "line": b.line, "error": b.error, "hint": b.HINT, "text": b.describe()}


def project_detail(name: str) -> dict:
    cfg = load_project(name)
    store, board = Store(cfg.db_path), Board.for_config(cfg)
    active = {r["ticket_id"]: r for r in store.active_runs()}
    events = [{"ts": _iso_local(e["ts"]), "ticket": e["ticket_id"], "kind": e["kind"], "message": e["message"]}
              for e in store.events(40)]
    tickets = board.tickets()
    waiting = _waiting_ids(cfg, tickets, active)
    background = ((read_state().get("projects") or {}).get(name) or {}).get("background") or []
    rows = [ticket_row(t, store, active, waiting, board.split_summary(t, tickets), cfg.workflow,
                       merge_stage(t, store, background), cfg.limits.max_resolver_runs) for t in tickets]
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
    cfg = load_project(name)
    store, board = Store(cfg.db_path), Board.for_config(cfg)
    try:
        t = board.get(tid)
    except KeyError:
        raise ApiError(HTTPStatus.NOT_FOUND, "no such ticket")
    except BrokenTicketError as e:
        raise ApiError(HTTPStatus.UNPROCESSABLE_ENTITY, f"{e}. Fix the header (quote titles that contain ': ').")
    active = {r["ticket_id"]: r for r in store.active_runs()}
    tickets = board.tickets()
    waiting = _waiting_ids(cfg, tickets, active)
    warnings: list[str] = []
    # Each part degrades to an empty value and a warning: the dashboard may not see the repo (Docker mounts ~/.koi only).
    return {**ticket_row(t, store, active, waiting, board.split_summary(t, tickets), cfg.workflow,
                          max_resolver=cfg.limits.max_resolver_runs), "text": t.text(), "blocked": blocked_info(t),
            **({"requested_by": t.requested_by} if t.requested_by else {}),  # key only when set (T-142)
            "shares_with": _part(warnings, "shared-file hints", lambda: ops.shares_with(cfg.repo, tickets, t, cfg.workflow), {}),
            "handoffs": _part(warnings, "handoffs", lambda: [{"name": h.name, "text": h.read_text()} for h in board.handoffs(t.id)], []),
            "runs": _part(warnings, "runs", lambda: [run_row(r) for r in store.runs(t.id, 50)], []),
            "resolutions": _part(warnings, "merge conflicts", lambda: [
                {"kind": r["kind"], "cost": round(r["cost"], 4), "files": r["files"],
                 "ts": _iso_local(r["ts"]), "text": ops.resolution_text(r)}
                for r in store.resolutions(ticket_id=t.id) if r["kind"] != "none"], []),
            "decisions": _part(warnings, "decisions", lambda: [
                {**d, "ts": _iso_local(d["ts"]), "text": ops.decision_text(d, ticket=False),
                 "timing": ops.merge_timing_text(d)} for d in store.decisions(t.id, 20)], []),
            "warnings": warnings}


def decisions_view(project: str | None, ticket: str | None, limit: int) -> dict:
    """Decision records, newest first, each with its plain sentence. Without `project`: all projects (global feed)."""
    limit = max(1, min(limit, 200))
    out = []
    for name in ([project] if project else config_mod.projects()):
        try:
            for d in Store(load_project(name).db_path).decisions(normalize_id(ticket) if ticket else None, limit):
                out.append({**d, "project": name, "text": ops.decision_text(d, ticket=False), "ts": _iso_local(d["ts"])})
        except Exception:
            if project:
                raise
    out.sort(key=lambda d: d["ts"], reverse=True)
    return {"decisions": out[:limit]}


def queue_view(project: str | None) -> dict:
    """The project's saved queue snapshot (None before its first tick)."""
    from koi import queue as queue_mod

    if not project:
        names = config_mod.projects()
        if len(names) != 1:
            raise ApiError(400, "project is required")
        project = names[0]
    return {"queue": queue_mod.load(Store(load_project(project).db_path))}


def _part(warnings: list[str], label: str, fn, default):
    """Run one part of a ticket's detail. On failure: `default`, plus a message in `warnings`, never a 500."""
    try:
        return fn()
    except Exception as e:
        warnings.append(f"{label} unavailable: {type(e).__name__}: {e}"[:300])
        return default


def actions_view() -> dict:
    """Open human actions across all projects, blocking first (stable: projects, then ticket order)."""
    out = []
    for name in config_mod.projects():
        try:
            board = Board.for_config(load_project(name))
            for t, a in ops.open_human_actions(board):
                out.append({"project": name, "ticket": t.id, "title": t.title, **a,
                            **({"can_apply": human_actions.can_apply(a)} if a.get("setting") else {})})
        except Exception:
            continue
    out.sort(key=lambda a: not a.get("blocking"))
    return {"actions": out}


def resolve_action(ticket: str, action: str, body: dict, apply: bool = False) -> dict:
    """Mark one open human action done (`apply`: write its setting first). `project` is needed: ticket ids
    repeat across projects."""
    cfg = load_project(_text(body, "project"))
    board = Board.for_config(cfg)
    try:
        msg = ops.resolve_human_action(board, normalize_id(ticket), action, apply=apply)
    except ValueError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e))
    except KeyError as e:
        raise ApiError(HTTPStatus.NOT_FOUND, str(e.args[0]) if e.args else "no such ticket or action")
    return {"ok": True, "message": msg}


def _jobs_engine(cfg):
    from koi.engine import Engine
    from koi.notify import Notifier

    store = Store(cfg.db_path)
    return Engine(cfg, store=store, notifier=Notifier(store, cfg.telegram.chat_ids, echo=False), bot=False)


def jobs_view(name: str) -> dict:
    """Idle jobs status (T-166); an empty list when the repo can't be read from here."""
    from koi import routines

    cfg = load_project(name)
    try:
        return {"jobs": routines.overview(_jobs_engine(cfg))}
    except Exception:
        return {"jobs": []}


def run_job(name: str, job: str) -> dict:
    from koi import routines

    cfg = load_project(name)
    try:
        res = routines.run(_jobs_engine(cfg), job)
        return {"ok": not res.startswith(f"{job}: failed"), "message": res}
    except ValueError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e))
    except Exception as e:
        raise ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, f"{job} failed: {e}")


def sweeps_view() -> dict:
    """Latest test sweep per project and branch, with the duration trend (oldest first). Never raises."""
    out = []
    for name in config_mod.projects():
        try:
            rows = Store(load_project(name).db_path).recent_sweeps(limit=200)
        except Exception:
            continue
        by: dict = {}
        for r in rows:  # newest first
            by.setdefault(r["branch"], []).append(r)
        for branch, rs in by.items():
            r = rs[0]
            out.append({"project": name, "branch": branch, "ts": r["ts"], "sha": r["sha"], "ok": r["ok"],
                        "failing": r["failing"], "flaky": r["flaky"], "duration_s": r["duration_s"],
                        "trend": [{"ts": x["ts"], "duration_s": x["duration_s"]} for x in reversed(rs[:20])]})
    return {"sweeps": out}


def models_view(name: str) -> dict:
    cfg = load_project(name)
    return modelstats.report(Store(cfg.db_path), cfg)


def overhead_view(name: str) -> dict:
    """Overhead of the last 7 days for the dashboard panel; `summary` is null when there is no data."""
    cfg = load_project(name)
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=7)).isoformat()
    rep = overhead.report(Store(cfg.db_path), Board.for_config(cfg), since)
    return {"summary": overhead.summary(rep), "report": rep, "text": overhead.report_text(rep)}


def transcript(name: str, run_id: int) -> dict:
    cfg = load_project(name)
    r = Store(cfg.db_path).run(run_id)
    if not r:
        raise ApiError(HTTPStatus.NOT_FOUND, "no such run")
    path = Path(r["workdir"] or "") / "out" / "stream.jsonl"
    if cfg.runs_dir.resolve() not in path.resolve().parents:
        raise ApiError(HTTPStatus.FORBIDDEN, "run outside the project")
    text = render(path)
    return {"run": run_row(r), "running": r["status"] == "running", "text": text[-60000:]}


SHOT_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
MAX_SHOTS = 20


def _shots_dir(name: str, run_id: int) -> Path | None:
    """`out/shots/` of a run, or None when the run, its dir or the containment check fails."""
    cfg = load_project(name)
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


# ------------------------------------------------------------------- actions
def _read_snapshot(name: str) -> dict | None:
    try:
        data = json.loads(paths.history_json(name).read_text())
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def history(name: str) -> dict:
    """Commits for the History tab: straight from git when the repo is visible (local dashboard),
    otherwise from the supervisor's snapshot (the Docker dashboard mounts only ~/.koi)."""
    cfg = load_project(name)
    h = None
    if Path(cfg.repo).is_dir():
        g = cfg.git
        try:
            h = gitops.snapshot(Path(cfg.repo), g.work_branch, g.release_branch)
            h.pop("details", None)
            h.update(source="git", updated=None, stale=False, note=None)
        except (OSError, gitops.GitError):  # a directory that is not a readable git repo: use the snapshot
            h = None
    if h is None:
        h = _read_snapshot(name)
        if h is None:
            return {"head": None, "commits": [], "source": "none", "stale": True, "note": "Start koi to see live history."}
        h.pop("details", None)
        h["source"] = "snapshot"
        h["stale"] = not read_state()["supervisor"].get("running")
        h["note"] = "koi is not running: start koi to see live history." if h["stale"] else None
    for c in h["commits"]:
        c["ts"] = _iso_local(c["ts"])
    h["updated"] = _iso_local(h.get("updated"))
    return h


def commit_detail(name: str, sha: str) -> dict:
    cfg = load_project(name)
    if not gitops._SHA.fullmatch(sha):
        raise ApiError(HTTPStatus.BAD_REQUEST, "bad commit id")
    if Path(cfg.repo).is_dir():
        try:
            c = gitops.show(Path(cfg.repo), sha)
        except ValueError:
            raise ApiError(HTTPStatus.BAD_REQUEST, "bad commit id")
        except (gitops.GitError, OSError):
            raise ApiError(HTTPStatus.NOT_FOUND, "no such commit")
    else:
        details = (_read_snapshot(name) or {}).get("details") or {}
        c = next((d for full, d in details.items() if full.startswith(sha.lower())), None)
        if c is None:
            raise ApiError(HTTPStatus.NOT_FOUND, "commit not in the snapshot")
        c = dict(c)
    c["ts"] = _iso_local(c["ts"])
    return c


def _text(body: dict, key: str, limit: int = 4000, required: bool = True) -> str | None:
    value = body.get(key)
    if value is None or not str(value).strip():
        if required:
            raise ApiError(HTTPStatus.BAD_REQUEST, f"{key} is required")
        return None
    return str(value).strip()[:limit]


def _kind(body: dict, required: bool = False) -> str:
    """`kind` is feature, bug or chore (default feature when absent)."""
    if "kind" not in body and not required:
        return "feature"
    kind = normalize_kind(body.get("kind")) if isinstance(body.get("kind"), str) else None
    if kind is None:
        raise ApiError(HTTPStatus.BAD_REQUEST, "kind must be feature, bug or chore")
    return kind


def _priority(body: dict, required: bool = False) -> int:
    """`priority` must be an integer 1-5; without it the legacy `urgent` flag means 1, else 3."""
    value = body.get("priority")
    if value is None or value == "":
        if required:
            raise ApiError(HTTPStatus.BAD_REQUEST, "priority must be 1-5")
        return 1 if body.get("urgent") else 3
    if isinstance(value, str) and re.fullmatch(r"\d+", value.strip()):
        value = int(value.strip())
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 5:
        raise ApiError(HTTPStatus.BAD_REQUEST, "priority must be 1-5")
    return value


def post_action(path: str, body: dict, method: str = "POST") -> dict:
    if path == "/api/mcp" or path.startswith("/api/mcp/"):
        return mcp_action(method, path, body)
    m = re.fullmatch(r"/api/projects/([^/]+)/jobs/([^/]+)/run", path)
    if m:
        return run_job(m.group(1), unquote(m.group(2)))
    m = re.fullmatch(r"/api/projects/([^/]+)/ideas", path)
    if m:
        cfg = load_project(m.group(1))
        text = _text(body, "text")
        title, _, rest = text.partition("\n")
        details = "\n".join(x for x in (rest.strip(), _text(body, "details", required=False)) if x) or None
        msg = ops.create_goal(Board.for_config(cfg), title[:120], details or (text if len(title) > 120 else None),
                              _priority(body), kind=_kind(body), requested_by=coauthor.local_identity(cfg.repo))
        return {"ok": True, "message": msg}
    m = re.fullmatch(r"/api/projects/([^/]+)/tickets/([^/]+)/kind", path)
    if m:
        cfg = load_project(m.group(1))
        board = Board.for_config(cfg)
        try:
            t = board.get(normalize_id(m.group(2)))
        except KeyError:
            raise ApiError(HTTPStatus.NOT_FOUND, "no such ticket")
        return {"ok": True, "message": ops.set_kind(board, t.id, _kind(body, required=True))}
    m = re.fullmatch(r"/api/projects/([^/]+)/tickets/([^/]+)/priority", path)
    if m:
        cfg = load_project(m.group(1))
        board = Board.for_config(cfg)
        try:
            t = board.get(normalize_id(m.group(2)))
        except KeyError:
            raise ApiError(HTTPStatus.NOT_FOUND, "no such ticket")
        priority = _priority(body, required=True)
        if t.status not in ("backlog", "planned"):
            raise ApiError(HTTPStatus.BAD_REQUEST, "priority can only change while a ticket is backlog or planned")
        return {"ok": True, "message": ops.set_priority(board, t.id, priority)}
    m = re.fullmatch(r"/api/projects/([^/]+)/(pause|resume)", path)
    if m:
        cfg = load_project(m.group(1))
        store, board = Store(cfg.db_path), Board.for_config(cfg)
        if m.group(2) == "pause":
            return {"ok": True, "message": ops.pause(store, board)}
        return {"ok": True, "message": ops.resume(store, board, force=bool(body.get("force")))}
    m = re.fullmatch(r"/api/actions/([^/]+)/([^/]+)/(resolve|apply)", path)
    if m:
        return resolve_action(unquote(m.group(1)), unquote(m.group(2)), body, apply=m.group(3) == "apply")
    m = re.fullmatch(r"/api/projects/([^/]+)/tickets/([^/]+)/(retry|pause|resume|done)", path)
    if m:
        cfg = load_project(m.group(1))
        store, board = Store(cfg.db_path), Board.for_config(cfg)
        tid, action = normalize_id(m.group(2)), m.group(3)
        try:
            if action == "retry":
                msg = ops.retry(board, tid, note=_text(body, "note", required=False), workflow=cfg.workflow)
            elif action == "pause":
                msg = ops.pause(store, board, tid)
            elif action == "resume":
                msg = ops.resume(store, board, tid)
            else:
                msg = ops.set_status(board, tid, "done", "marked done in the dashboard")
        except KeyError:
            raise ApiError(HTTPStatus.NOT_FOUND, "no such ticket")
        return {"ok": True, "message": msg}
    m = re.fullmatch(r"/api/projects/([^/]+)/release", path)
    if m:
        load_project(m.group(1))
        version = _text(body, "version", 32, required=False)
        if version and not re.fullmatch(r"v?\d+\.\d+\.\d+", version):
            raise ApiError(HTTPStatus.BAD_REQUEST, "version must look like 1.2.3")
        submit_request("release", project=m.group(1), version=version)
        return {"ok": True, "message": "releasing… (the result appears here in a few seconds)"}
    m = re.fullmatch(r"/api/projects/([^/]+)/stop", path)
    if m:
        load_project(m.group(1))
        submit_request("stop_runs", project=m.group(1))
        return {"ok": True, "message": "stopping runs… (the supervisor does this within a few seconds)"}
    m = re.fullmatch(r"/api/projects/([^/]+)/workflow", path)
    if m:
        return save_workflow(m.group(1), body)
    m = re.fullmatch(r"/api/projects/([^/]+)/roles/([^/]+)(/reset)?", path)
    if m:
        if m.group(3):
            return reset_role(m.group(1), unquote(m.group(2)))
        return save_role(m.group(1), unquote(m.group(2)), body)
    if path == "/api/skills/roles":
        return save_skill_role(None, body)
    m = re.fullmatch(r"/api/projects/([^/]+)/skills/roles", path)
    if m:
        return save_skill_role(m.group(1), body)
    if path == "/api/settings":
        return save_settings(None, body)
    m = re.fullmatch(r"/api/projects/([^/]+)/settings", path)
    if m:
        return save_settings(m.group(1), body)
    if path == "/api/stop":
        submit_request("stop_runs")
        return {"ok": True, "message": "stopping all runs…"}
    if path == "/api/detect":
        return detect_repo(_text(body, "repo", 500))
    if path == "/api/projects":
        mode = body.get("mode")
        if mode == "new":
            name = _text(body, "name", 64)
            submit_request("new_project", name=name, idea=_text(body, "idea", required=False),
                           auto_merge=bool(body.get("auto_merge", True)), ticket_kind=_kind(body))
            return {"ok": True, "message": f"creating {name}… it appears here in a few seconds"}
        if mode == "add":
            extra = {k: _text(body, k, n, False) for k, n in
                     (("verify", 500), ("base_branch", 100), ("work_branch", 100), ("runner", 10))}
            if extra["runner"] not in (None, "docker", "local"):
                raise ApiError(HTTPStatus.BAD_REQUEST, "runner must be 'docker' or 'local'")
            for k in ("base_branch", "work_branch"):
                v = extra[k]
                if v and (not re.fullmatch(r"[A-Za-z0-9._/-]+", v) or v.startswith("-") or ".." in v):
                    raise ApiError(HTTPStatus.BAD_REQUEST, f"{k} is not a valid git branch name")
            submit_request("add_project", repo=_text(body, "repo", 500), name=_text(body, "name", 64, False),
                           auto_merge=bool(body.get("auto_merge", False)),
                           **{k: v for k, v in extra.items() if v})
            return {"ok": True, "message": "adding the project…"}
        raise ApiError(HTTPStatus.BAD_REQUEST, "mode must be 'new' or 'add'")
    raise ApiError(HTTPStatus.NOT_FOUND, "unknown action")


def detect_repo(repo: str) -> dict:
    """What koi detects for a repo path; `{"error": ...}` when it is not a readable git repo (the UI then adds plainly)."""
    try:
        path = Path(repo).expanduser()
        if not (path / ".git").exists():
            return {"error": f"{path} is not a git repository (or not visible to the dashboard)"}
        return detect_mod.detect(path).to_dict()
    except OSError as e:
        return {"error": f"cannot read {repo}: {e.strerror or e}"}


# --------------------------------------------------------------------- settings
RESTART_COMMAND = "koi down && koi up"


class SettingsError(Exception):
    def __init__(self, errors: dict[str, str]):
        super().__init__("; ".join(errors.values()))
        self.errors = errors


def _settings_target(project: str | None) -> tuple[str, str | None, str]:
    """(scope, project name, secret scope). Raises ApiError 404 for an unknown project."""
    if project is None:
        return "global", None, "secret_shared"
    load_project(project)
    return "project", project, "secret_project"


def _settings_for(project: str | None) -> list[settings_mod.Setting]:
    scope, _, secret_scope = _settings_target(project)
    return [s for s in settings_mod.all_settings()
            if (s.scope == secret_scope if s.secret else s.scope == scope or (project is None and settings_mod.machine_wide_ok(s)))]


def _scope_of(s: settings_mod.Setting, project: str | None) -> str:
    """The settings scope a row of this page is stored in (machine-wide page: project keys are `defaults`)."""
    scope, _, secret_scope = _settings_target(project)
    if s.secret:
        return secret_scope
    return "global_default" if project is None and s.scope == "project" else scope


def settings_view(project: str | None) -> dict:
    """The settings schema of one scope with current values. Secrets: only {secret, set}, never a value."""
    scope, name, secret_scope = _settings_target(project)
    items = []
    for s in _settings_for(project):
        row_scope = _scope_of(s, project)
        cur = settings_mod.get(row_scope, name, s.key)
        item = {"key": s.key, "label": s.label, "applies_to": s.applies_to, "type": s.type, "group": s.group, "help": s.help, "restart": s.restart,
                "secret": s.secret, "choices": list(s.choices), "min": s.min, "max": s.max,
                "nullable": s.nullable, "family": s.family}
        if s.secret:
            item["set"] = bool(cur["set"])
        else:
            item.update(default=s.default, value=cur["value"], is_default=cur["is_default"], set=cur["set"])
            if project is not None and s.scope == "project":
                r = settings_mod.resolve(name, s.key)
                item.update(value=r["value"], is_default=r["origin"] == "built-in default", origin=r["origin"],
                            machine_value=r["machine_value"], set_in_project=r["set_in_project"],
                            set_in_machine=r["set_in_machine"], machine_wide_ok=settings_mod.machine_wide_ok(s))
            elif project is None:
                item["origin"] = "machine-wide" if cur["set"] else "built-in default"
                if row_scope == "global_default":
                    item["scope"] = "global_default"
                    item["overridden_by"] = settings_mod.overrides(s.key)
        items.append(item)
    out = {"scope": scope, "project": name, "restart_command": RESTART_COMMAND,
           "groups": [{"id": g, "help": h} for g, h in settings_mod.GROUPS.items()], "settings": items}
    if name:
        out["billing_mode"] = settings_mod.get("project", name, "billing.mode")["value"]
        out["machine"] = _machine_items()
    return out


def _machine_items() -> list[dict]:
    """Machine-wide values for the project page: read-only, never secrets (edit them in the machine-wide scope)."""
    rows = []
    for s in settings_mod.all_settings():
        if s.scope != "global" or s.secret:
            continue
        cur = settings_mod.get("global", None, s.key)
        rows.append({"key": s.key, "label": s.label, "group": s.group, "help": s.help, "type": s.type,
                     "value": cur["value"], "is_default": cur["is_default"], "restart": s.restart,
                     "readonly": s.restart})
    return rows


def save_settings(project: str | None, body: dict) -> dict:
    """POST body {changes: {key: value}, reset: [keys]}. 400 {errors: {key: message}} when any value is bad."""
    scope, name, secret_scope = _settings_target(project)
    changes, reset = body.get("changes", {}), body.get("reset", [])
    if not isinstance(changes, dict) or not isinstance(reset, list) or not all(isinstance(k, str) for k in reset):
        raise ApiError(HTTPStatus.BAD_REQUEST, "changes must be an object and reset a list of keys")
    known = {s.key: s for s in _settings_for(project)}
    plan: dict = {}
    errors: dict[str, str] = {}
    for key in reset:
        if key in known:
            plan[key] = settings_mod.RESET
        else:
            errors[key] = f"{key}: not a setting of this scope"
    for key, raw in changes.items():
        s = known.get(key)
        if s is None:
            errors[key] = f"{key}: not a setting of this scope"
        elif key in plan:
            errors[key] = f"{key}: cannot be changed and reset at once"
        elif s.secret and raw == "":
            plan[key] = settings_mod.RESET  # an empty secret clears it
        else:
            try:
                settings_mod.validate(s, settings_mod.parse(s, raw))
                plan[key] = raw
            except ValueError as e:
                msg = str(e)
                errors[key] = f"{key}: invalid secret" if s.secret and isinstance(raw, str) and raw in msg else msg
    if errors:
        raise SettingsError(errors)
    by_scope: dict[str, dict] = {}
    for key, value in plan.items():
        by_scope.setdefault(_scope_of(known[key], project), {})[key] = value
    written = False
    try:
        for sc, ch in by_scope.items():
            written = bool(settings_mod.apply_changes(sc, name, ch)) or written
    except ValueError as e:  # the whole file would not load (apply_changes writes nothing then)
        raise SettingsError({"_": str(e)})
    restart = [k for k in plan if known[k].restart] if written else []
    return {"ok": True, "changed": written, "restart_needed": restart, "restart_command": RESTART_COMMAND,
            "settings": settings_view(project)}


# --------------------------------------------------------------------- Skills (T-245)
def _role_map(value: Any) -> dict[str, list[str]]:
    """A `skills.roles` value as {role: [names]} (entries that are not lists are ignored)."""
    if not isinstance(value, dict):
        return {}
    return {str(r): list(n) for r, n in value.items() if isinstance(n, list)}


def _skills_project(name: str | None) -> None:
    """404 for an unknown project. Unlike load_project this does not validate the whole config: a stale skill name
    in it is exactly what the Skills section has to show and fix."""
    if name is not None and (not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", name) or not config_mod.exists(name)):
        raise ApiError(HTTPStatus.NOT_FOUND, "no such project")


def save_skill_role(project: str | None, body: dict) -> dict:
    """POST {role, skills}: set one role's list at this scope (machine-wide, or the project); `skills: []` = none.
    POST {role, clear: true}: drop this scope's list for the role (a project then follows the machine-wide one).
    Writes only that key, comments kept, checked like the file loader: the same as `koi skills assign`."""
    _skills_project(project)
    role = body.get("role")
    if not isinstance(role, str):
        raise ApiError(HTTPStatus.BAD_REQUEST, "role must be a role name")
    try:
        prompts.check_role_name(role)
    except ValueError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e))
    clear = body.get("clear") is True
    names = body.get("skills")  # a body with neither `skills` nor `clear` is refused, never read as a clear
    if not clear:
        if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
            raise ApiError(HTTPStatus.BAD_REQUEST, "skills must be a list of skill names")
        errs = skills_mod.check_names(f"skills.roles.{role}", list(dict.fromkeys(names)))
        if errs:
            raise ApiError(HTTPStatus.BAD_REQUEST, "; ".join(errs))
    scope, pname = ("project", project) if project is not None else ("global_default", None)
    path = _SKILL_ROLES_PATH[scope]
    try:
        text = settings_mod._read(scope, pname)
        present, cur = settings_mod.read_path(scope, pname, path)
        if clear:
            new = text if not (present and isinstance(cur, dict) and role in cur) else \
                settings_mod._prune_empty(yamledit.delete_key(text, [*path, role]), path)
        else:
            new = yamledit.set_value(text, [*path, role], list(dict.fromkeys(names)))
        settings_mod.check_text(scope, pname, new)
    except ValueError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e))
    changed = new != text
    if changed:
        settings_mod.write_file(scope, pname, new)
    return {"ok": True, "changed": changed, **skills_view(project)}


_SKILL_ROLES_PATH = {"global_default": ["defaults", "skills", "roles"], "project": ["skills", "roles"]}


def skills_view(project: str | None) -> dict:
    """Skills and their role assignment for one scope: machine-wide (`defaults:`), or a project whose list for a role
    replaces the machine-wide one. Read-only: a save goes through the settings endpoint for `skills.roles`
    (the whole map of this scope). File add/remove stays in the CLI."""
    _skills_project(project)
    known = skills_mod.discover()
    machine_cur = settings_mod.get("global_default", None, "skills.roles")
    machine_own = _role_map(machine_cur["value"]) if machine_cur["set"] else {}
    # What runs get machine-wide: the bundled default per role (as config._build_skills), then the file's roles.
    machine_effective = {**config_mod.default_skill_roles(known), **machine_own}
    if project is None:
        own = machine_own
        effective = machine_effective
        inherited: dict[str, list[str]] = {}
    else:
        proj_cur = settings_mod.get("project", project, "skills.roles")
        own = _role_map(proj_cur["value"]) if proj_cur["set"] else {}
        inherited = machine_effective
        effective = {**inherited, **own}
    names = set(prompts.builtin_roles()) | set(effective) | set(own)
    if project is not None:
        names |= {n for n, _ in prompts.list_roles(paths.project_roles_dir(project))}
    roles = [{"name": r, "skills": list(effective.get(r, [])), "set_here": r in own,
              "inherited": list(inherited.get(r, [])) if project is not None else None}
             for r in sorted(names)]
    skills = []
    for s in sorted(known.values(), key=lambda x: x.name):
        md = s.path / "SKILL.md"
        skills.append({"name": s.name, "source": s.source, "description": s.description,
                       "approx_tokens": (md.stat().st_size // 4) if md.is_file() else 0})
    user = skills_mod.user_dir()
    problems = []
    if user.is_dir():
        for folder in sorted(user.iterdir()):
            if folder.name.startswith(".") or not folder.is_dir():
                continue
            problems += skills_mod.problems(folder)
    assigned = {n for lst in effective.values() for n in lst}
    return {"scope": "project" if project is not None else "global", "project": project, "skills": skills,
            "roles": roles, "own": own, "unknown": sorted(assigned - set(known)), "problems": problems}


# --------------------------------------------------------------------- MCP servers (T-194)
_MCP_FIELDS = ("transport", "command", "args", "url", "env", "secret_env", "headers", "secret_headers", "description",
               "enabled", "writes_outside_repo")


def _mcp_scope(project) -> tuple[str, str | None]:
    if project in (None, ""):
        return "global_default", None
    if not isinstance(project, str):
        raise ApiError(HTTPStatus.BAD_REQUEST, "project must be a project name")
    load_project(project)
    return "project", project


def _mcp_own(scope: str, pname: str | None) -> dict:
    return mcp_cli._own(scope, pname)


def _mcp_write(scope: str, pname: str | None, path: list[str], value=None, delete: bool = False, drop=()) -> None:
    """Like `koi mcp`'s writer: comments kept, the whole file must still load; errors are 400 (no printing)."""
    old = settings_mod._read(scope, pname)
    new = old
    if delete:
        new = settings_mod._prune_empty(yamledit.delete_key(new, path), path[:-1])
    else:
        for k in drop:
            new = yamledit.delete_key(new, [*path, k])
        for p, v in mcp_cli._leaves(path, value):
            new = yamledit.set_value(new, p, v)
    if new == old:
        return
    try:
        settings_mod.check_text(scope, pname, new)
    except ValueError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e))
    settings_mod.write_file(scope, pname, new)


def _mcp_secrets(scope: str, pname: str | None, d: dict, values) -> None:
    """Write the given secret values to the env file (mode 600). Only names the definition declares are accepted."""
    if values in (None, {}):
        return
    if not isinstance(values, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in values.items()):
        raise ApiError(HTTPStatus.BAD_REQUEST, "secrets must be an object of variable name to text value")
    declared = mcp_cli._secret_vars(d)
    bad = [k for k in values if k not in declared]
    if bad:
        raise ApiError(HTTPStatus.BAD_REQUEST, f"secrets: {', '.join(bad)} not declared in secret_env / secret_headers")
    sc, n = mcp_cli._secret_files(scope, pname)
    text = settings_mod._read(sc, n)
    changed = False
    for var, value in values.items():
        if not value:
            continue  # empty = leave as is
        try:
            text = yamledit.env_set(text, var, value)
        except ValueError:
            raise ApiError(HTTPStatus.BAD_REQUEST, f"{var}: this value cannot be stored")
        changed = True
    if changed:
        settings_mod.write_file(sc, n, text)


def mcp_view(project: str | None) -> dict:
    """Servers (secrets as {name, set}) and, for a project, its stages with their MCP assignments. Never a secret value."""
    scope, pname = _mcp_scope(project)
    mine = {"machine-wide": _mcp_own("global_default", None)}
    if pname:
        mine["project"] = _mcp_own("project", pname)
    eff = mcp_cli._effective(pname)
    servers = []
    for name in sorted(eff):
        item: dict = {"name": name, "origin": [k for k, v in mine.items() if name in v]}
        try:
            s = mcp_mod.validate_server(name, eff[name])
        except ValueError as e:
            servers.append({**item, "valid": False, "error": str(e), "enabled": False})
            continue
        servers.append({**item, "valid": True, "transport": s.transport, "command": s.command, "args": s.args,
                        "url": s.url, "env": s.env, "headers": s.headers, "description": s.description,
                        "enabled": s.enabled, "writes_outside_repo": s.writes_outside_repo,
                        "approved_stages": s.approved_stages,
                        "secret_env": [{"name": v, "set": mcp_cli._secret_is_set(pname, v)} for v in s.secret_env],
                        "secret_headers": [{"header": h, "name": v, "set": mcp_cli._secret_is_set(pname, v)}
                                           for h, v in s.secret_headers.items()]})
    stages = []
    if pname:
        wf, _ = mcp_cli._workflow(pname)
        for st in wf.stages:
            stages.append({"id": st.id, "servers": [{"server": u.server, "allow": u.allow, "deny": u.deny}
                                                    for u in mcp_mod.parse_uses(st.id, st.mcp)]})
    return {"scope": scope, "project": pname, "servers": servers, "stages": stages}


def _mcp_definition(body: dict, base: dict | None) -> dict:
    if "approved_stages" in body:
        raise ApiError(HTTPStatus.BAD_REQUEST, "approved_stages cannot be set here: approve a stage when assigning it")
    d = dict(base or {})
    for k in _MCP_FIELDS:
        if k in body:
            if body[k] is None:
                d.pop(k, None)
            else:
                d[k] = body[k]
    if d.get("writes_outside_repo") is False:
        d.pop("approved_stages", None)
    if "transport" not in d and d.get("url"):
        d["transport"] = "http"
    return d


def _mcp_validated(name: str, d: dict) -> dict:
    try:
        mcp_mod.validate_server(name, d)
    except ValueError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e))
    return d


def _mcp_users(name: str, pname: str) -> list[str]:
    return mcp_cli._users(name, pname)


def _mcp_assign(body: dict) -> dict:
    pname = body.get("project")
    if not isinstance(pname, str) or not pname:
        raise ApiError(HTTPStatus.BAD_REQUEST, "assign needs a project (stages belong to its workflow)")
    load_project(pname)
    stage_id, items = body.get("stage"), body.get("servers", [])
    if not isinstance(stage_id, str) or not isinstance(items, list):
        raise ApiError(HTTPStatus.BAD_REQUEST, "stage must be a stage id and servers a list")
    wf, raw = mcp_cli._workflow(pname)
    if stage_id not in wf.ids:
        raise ApiError(HTTPStatus.BAD_REQUEST, f"unknown stage {stage_id!r} (stages: {', '.join(wf.ids)})")
    try:
        uses = mcp_mod.parse_uses(stage_id, items)
    except ValueError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e))
    for u in uses:
        for fld in (u.allow, u.deny):
            if not isinstance(fld, list) or not all(isinstance(t, str) and mcp_mod.TOOL_RE.match(t) for t in fld):
                raise ApiError(HTTPStatus.BAD_REQUEST, f"{u.server}: allow and deny must be lists of tool names")
    if len({u.server for u in uses}) != len(uses):
        raise ApiError(HTTPStatus.BAD_REQUEST, "a server can be listed once per stage")
    eff = mcp_cli._effective(pname)
    unknown = [u.server for u in uses if u.server not in eff]
    if unknown:
        raise ApiError(HTTPStatus.BAD_REQUEST, f"unknown server(s): {', '.join(unknown)}")
    need = [u.server for u in uses
            if eff[u.server].get("writes_outside_repo") and stage_id not in (eff[u.server].get("approved_stages") or [])]
    if need and body.get("approve") is not True:
        raise ApiError(HTTPStatus.FORBIDDEN, f"{', '.join(need)} can write outside the repository: a person must "
                       f"approve it for stage {stage_id!r} (send \"approve\": true). Nothing was changed.")
    stages = mcp_cli._materialize(wf, raw)
    st = next(s for s in stages if str(s["id"]) == stage_id)
    new_items = []
    for u in uses:
        if u.allow or u.deny:
            new_items.append({"server": u.server, **({"allow": u.allow} if u.allow else {}),
                              **({"deny": u.deny} if u.deny else {})})
        else:
            new_items.append(u.server)
    st["mcp"] = new_items
    if not new_items:
        st.pop("mcp", None)
    text = settings_mod._read("project", pname)
    for n in need:
        cur = list(_mcp_own("project", pname).get(n, {}).get("approved_stages") or eff[n].get("approved_stages") or [])
        text = yamledit.set_value(text, ["mcp", "servers", n, "approved_stages"], [*cur, stage_id])
    try:
        text = settings_mod.block_text("project", pname, "workflow", stages, text=text)
        settings_mod.check_text("project", pname, text)
    except ValueError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e))
    changed = text != settings_mod.file_for("project", pname).read_text()
    if changed:
        settings_mod.write_file("project", pname, text)
    return {"ok": True, "changed": changed, "approved": need, **mcp_view(pname)}


def mcp_action(method: str, path: str, body: dict) -> dict:
    """Write endpoints of the MCP page. Secret values may arrive in `secrets`; they are written to the env file and
    scrubbed from any error text."""
    sec = body.get("secrets")
    values = [v for v in sec.values() if isinstance(v, str) and v] if isinstance(sec, dict) else []
    try:
        return _mcp_action(method, path, body)
    except ApiError as e:
        msg = str(e)
        for v in values:
            msg = msg.replace(v, "***")
        raise ApiError(e.status, msg) from None
    except ValueError as e:
        msg = str(e)
        for v in values:
            msg = msg.replace(v, "***")
        raise ApiError(HTTPStatus.BAD_REQUEST, msg) from None


def _mcp_action(method: str, path: str, body: dict) -> dict:
    if path == "/api/mcp/assign":
        if method != "PUT":
            raise ApiError(HTTPStatus.METHOD_NOT_ALLOWED, "use PUT /api/mcp/assign")
        return _mcp_assign(body)
    m = re.fullmatch(r"/api/mcp/([^/]+)/(enable|disable)", path)
    if m and method == "POST":
        name, on = unquote(m.group(1)), m.group(2) == "enable"
        scope, pname = _mcp_scope(body.get("project"))
        if name not in _mcp_own(scope, pname):
            if not (pname and name in _mcp_own("global_default", None)):  # a project may override only the flag
                raise ApiError(HTTPStatus.NOT_FOUND, f"no server {name!r}")
        _mcp_write(scope, pname, [*mcp_cli._path(scope), name, "enabled"], on)
        return {"ok": True, **mcp_view(pname)}
    if path == "/api/mcp" and method == "POST":
        scope, pname = _mcp_scope(body.get("project"))
        name = body.get("name")
        if not isinstance(name, str) or name == "assign":
            raise ApiError(HTTPStatus.BAD_REQUEST, "name must be a server name (lowercase letters, digits, - and _)")
        if name in _mcp_own(scope, pname):
            raise ApiError(HTTPStatus.CONFLICT, f"server {name!r} already exists here (edit it instead)")
        d = _mcp_validated(name, _mcp_definition(body, None))
        _mcp_write(scope, pname, [*mcp_cli._path(scope), name], d)
        _mcp_secrets(scope, pname, d, body.get("secrets"))
        return {"ok": True, **mcp_view(pname)}
    m = re.fullmatch(r"/api/mcp/([^/]+)", path)
    if m and method in ("PUT", "DELETE"):
        name = unquote(m.group(1))
        scope, pname = _mcp_scope(body.get("project"))
        own = _mcp_own(scope, pname)
        if name not in own:
            raise ApiError(HTTPStatus.NOT_FOUND, f"no server {name!r} at this level")
        if method == "PUT":
            d = _mcp_validated(name, _mcp_definition(body, own[name]))
            _mcp_write(scope, pname, [*mcp_cli._path(scope), name], d, drop=tuple(k for k in own[name] if k not in d))
            _mcp_secrets(scope, pname, d, body.get("secrets"))
        else:
            for p in ([pname] if pname else config_mod.projects()):
                if pname is None and name in _mcp_own("project", p):
                    continue
                used = _mcp_users(name, p)
                if used:
                    raise ApiError(HTTPStatus.CONFLICT, f"{name} is assigned to stage(s) {', '.join(used)} of project "
                                   f"{p}; unassign first")
            _mcp_write(scope, pname, [*mcp_cli._path(scope), name], delete=True)
        return {"ok": True, **mcp_view(pname)}
    raise ApiError(HTTPStatus.NOT_FOUND, "unknown action")


# --------------------------------------------------------------------- workflow and roles (T-092)
STAGE_KEYS = ("id", "title", "kind", "roles", "model", "tools", "skills", "tool", "command", "max_turns", "on_pass", "on_fail", "max_loops")


def _stage_dict(st) -> dict:
    return {k: getattr(st, k) for k in STAGE_KEYS}


def _workflow_state(name: str) -> tuple[bool, object]:
    try:
        return settings_mod.read_path("project", name, ["workflow"])
    except ValueError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e))


LEGEND = {"agent": "an AI works on it", "automatic": "koi does it without AI", "human": "waits for you"}
_AGENT_ONLY = ("roles", "model", "tools", "max_turns")  # `tool`/`command` stay: `planned` carries the build executor (T-094)


def _derived_kind(st, cfg) -> tuple[str, str | None]:
    """(kind, description) as shown. ready_to_merge follows git.auto_merge; display only, never stored."""
    if st.id == "ready_to_merge":
        g = cfg.git
        if g.auto_merge:
            return "automatic", f"Merging into {g.work_branch}: rebase/merge, verify_command, push"
        return "human", "waiting for you to merge the PR"
    return st.kind, None


def _stage_view(st, cfg) -> dict:
    d = _stage_dict(st)
    kind, desc = _derived_kind(st, cfg)
    d["stored_kind"] = st.kind
    d["kind"] = kind
    d["label"] = workflow_mod.lane_label(st.id, Workflow([st]))
    d["description"] = desc or (workflow_mod.LANES[st.id][1] if st.id in workflow_mod.LANES else "")
    if kind != "agent":
        for k in _AGENT_ONLY:
            d.pop(k, None)
    if st.id == workflow_mod.END:
        for k in ("on_pass", "on_fail", "max_loops"):
            d.pop(k, None)
    return d


def workflow_view(name: str) -> dict:
    """The project's workflow as stages, the roles to choose from and how many tickets sit in each stage."""
    cfg = load_project(name)
    present, raw = _workflow_state(name)
    wf = workflow_mod.parse_workflow(raw if present else None)
    counts: dict[str, int] = {}
    for t in Board.for_config(cfg).tickets():
        counts[t.status] = counts.get(t.status, 0) + 1
    source = "default" if not present else ("preset" if isinstance(raw, str) else "custom")
    return {"project": name, "source": source, "preset": raw if isinstance(raw, str) else None,
            "stages": [_stage_view(s, cfg) for s in wf.stages], "counts": counts,
            "side_lanes": [{"id": i, "label": workflow_mod.LANES[i][0], "description": workflow_mod.LANES[i][1],
                            "count": counts.get(i, 0)} for i in ("needs_human", "paused")],
            "legend": LEGEND, "release": _release_block(cfg, name),
            "errors": workflow_mod.validate(wf), "presets": list(workflow_mod.PRESETS),
            "preset_stages": {n: [_stage_dict(s) for s in workflow_mod.preset(n).stages] for n in workflow_mod.PRESETS},
            "kinds": list(workflow_mod.KINDS), "models": list(workflow_mod.MODELS),
            "tools": executors.project_names(),  # stage tool dropdown; "" = the project's tool
            "roles": [n for n, _ in prompts.list_roles(paths.project_roles_dir(name))
                      if n not in prompts.STANDALONE_ROLES]}


def _release_block(cfg, name: str) -> dict:
    g = cfg.git
    enabled = bool(g.work_branch and g.work_branch != g.release_branch)
    try:
        info = release_info(cfg, Store(cfg.db_path), Board.for_config(cfg))
        unreleased = [u["id"] for u in info["unreleased"]]
    except Exception:
        unreleased = []
    mins = cfg.limits.remote_sync_minutes
    return {"enabled": enabled, "work_branch": g.work_branch, "release_branch": g.release_branch,
            "unreleased": unreleased, "next_check": f"every {mins} min while koi runs"}


def save_workflow(name: str, body: dict) -> dict:
    """POST/PUT {stages: [...]} or {preset: NAME}, optional move_to (a surviving stage for tickets of removed stages).

    400 {error, errors: [...]} (nothing written) for an invalid workflow, an unknown role, or removed stages that
    hold tickets without a valid move_to."""
    load_project(name)
    present, old_raw = _workflow_state(name)
    try:
        old_wf = workflow_mod.parse_workflow(old_raw if present else None)
        if isinstance(body.get("preset"), str):
            raw_new = body["preset"]
            wf_new = workflow_mod.preset(raw_new)
        elif isinstance(body.get("stages"), list):
            raw_new = [{k: v for k, v in st.items() if v is not None} if isinstance(st, dict) else st
                       for st in body["stages"]]
            for st in raw_new:  # the derived kind (auto_merge) is display only: keep what is stored
                if isinstance(st, dict):  # derived display fields are never stored
                    st.pop("label", None), st.pop("description", None)
                    sk = st.pop("stored_kind", None)
                    if st.get("id") == "ready_to_merge":
                        old_st = next((s for s in old_wf.stages if s.id == "ready_to_merge"), None)
                        if old_st is not None:
                            sk = old_st.kind  # always the stored kind, even if the client did not echo it
                        if sk:
                            st["kind"] = sk
            wf_new = workflow_mod.parse_workflow(raw_new)
        else:
            raise ValueError("send {stages: [...]} or {preset: NAME}")
    except (ValueError, TypeError) as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e), [str(e)])
    errors = workflow_mod.validate(wf_new)
    known = {n for n, _ in prompts.list_roles(paths.project_roles_dir(name))}
    for st in wf_new.stages:
        for r in st.roles:
            if r not in known:
                errors.append(f"stage {st.id}: unknown role {r!r}")
    if errors:
        raise ApiError(HTTPStatus.BAD_REQUEST, errors[0] if len(errors) == 1 else f"{len(errors)} problems in the workflow", errors)
    move_to = body.get("move_to")
    if move_to is not None and not isinstance(move_to, str):
        raise ApiError(HTTPStatus.BAD_REQUEST, "move_to must be a stage id")
    text = settings_mod.block_text("project", name, "workflow", raw_new)
    target = settings_mod.file_for("project", name)
    if text == (target.read_text() if target.exists() else ""):
        return {"ok": True, "changed": False, "moved": [], "workflow": workflow_view(name)}
    try:
        settings_mod.check_text("project", name, text)
        removed, moving = ops.workflow_removal(name, old_wf, wf_new, move_to)
    except ValueError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e), [str(e)])
    moved = ops.workflow_move(name, wf_new, removed, moving, move_to) if moving else []
    settings_mod.write_file("project", name, text)
    return {"ok": True, "changed": True, "moved": moved, "workflow": workflow_view(name)}


def _role_name(name: str) -> str:
    try:
        return prompts.check_role_name(name)
    except ValueError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e))


def _role_file(project: str, role: str):
    load_project(project)
    return paths.project_roles_dir(project) / f"{_role_name(role)}.md"


def roles_view(project: str) -> dict:
    load_project(project)
    return {"project": project, "roles": [{"name": n, "kind": k} for n, k in
                                         prompts.list_roles(paths.project_roles_dir(project))]}


def role_view(project: str, role: str) -> dict:
    f = _role_file(project, role)
    kind = prompts.role_kind(role, paths.project_roles_dir(project))
    if kind is None:
        raise ApiError(HTTPStatus.NOT_FOUND, f"no role {role!r}")
    builtin = prompts.builtin_text(role)
    return {"name": role, "kind": kind, "text": f.read_text() if f.is_file() else builtin,
            "has_builtin": builtin is not None, "differs": kind == "override" and f.read_text() != builtin}


def save_role(project: str, role: str, body: dict) -> dict:
    f = _role_file(project, role)
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ApiError(HTTPStatus.BAD_REQUEST, "text must be a non-empty string")
    if len(text) > 200_000:
        raise ApiError(HTTPStatus.BAD_REQUEST, "text is too long")
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text if text.endswith("\n") else text + "\n")
    return {"ok": True, "role": role_view(project, role), "roles": roles_view(project)["roles"]}


def reset_role(project: str, role: str) -> dict:
    """Delete the project's file: the built-in is used again (a custom role disappears)."""
    f = _role_file(project, role)
    if not f.is_file() and prompts.builtin_text(role) is None:
        raise ApiError(HTTPStatus.NOT_FOUND, f"no role {role!r}")
    custom = prompts.builtin_text(role) is None
    f.unlink(missing_ok=True)
    return {"ok": True, "deleted": custom, "role": None if custom else role_view(project, role),
            "roles": roles_view(project)["roles"]}


def role_diff(project: str, role: str) -> dict:
    """Unified diff of the built-in (nothing, for a custom role) against the project's file."""
    f = _role_file(project, role)
    builtin = prompts.builtin_text(role)
    if not f.is_file():
        if builtin is None:
            raise ApiError(HTTPStatus.NOT_FOUND, f"no role {role!r}")
        return {"name": role, "diff": "", "same": True}
    text = "".join(difflib.unified_diff((builtin or "").splitlines(keepends=True), f.read_text().splitlines(keepends=True),
                                        fromfile=f"built-in/{role}.md", tofile=f"project/{role}.md"))
    return {"name": role, "diff": text, "same": not text}


# --------------------------------------------------------------------- HTTP
GETS = [
    (re.compile(r"/api/actions"), lambda m: actions_view()),
    (re.compile(r"/api/sweeps"), lambda m: sweeps_view()),
    (re.compile(r"/api/projects/([^/]+)/workflow"), lambda m: workflow_view(m.group(1))),
    (re.compile(r"/api/projects/([^/]+)/roles"), lambda m: roles_view(m.group(1))),
    (re.compile(r"/api/projects/([^/]+)/roles/([^/]+)/diff"), lambda m: role_diff(m.group(1), unquote(m.group(2)))),
    (re.compile(r"/api/projects/([^/]+)/roles/([^/]+)"), lambda m: role_view(m.group(1), unquote(m.group(2)))),
    (re.compile(r"/api/skills"), lambda m: skills_view(None)),
    (re.compile(r"/api/projects/([^/]+)/skills"), lambda m: skills_view(m.group(1))),
    (re.compile(r"/api/settings"), lambda m: settings_view(None)),
    (re.compile(r"/api/projects/([^/]+)/settings"), lambda m: settings_view(m.group(1))),
    (re.compile(r"/api/overview"), lambda m: overview()),
    (re.compile(r"/api/lan"), lambda m: lan_mod.lan_status(config_mod.load_global())),
    (re.compile(r"/api/devices"), lambda m: {"devices": devices.list_devices()}),
    (re.compile(r"/api/projects/([^/]+)/jobs"), lambda m: jobs_view(m.group(1))),
    (re.compile(r"/api/projects/([^/]+)/models"), lambda m: models_view(m.group(1))),
    (re.compile(r"/api/projects/([^/]+)/overhead"), lambda m: overhead_view(m.group(1))),
    (re.compile(r"/api/projects/([^/]+)"), lambda m: project_detail(m.group(1))),
    (re.compile(r"/api/projects/([^/]+)/tickets/([^/]+)"), lambda m: ticket_detail(m.group(1), m.group(2))),
    (re.compile(r"/api/projects/([^/]+)/history"), lambda m: history(m.group(1))),
    (re.compile(r"/api/projects/([^/]+)/commits/([^/]+)"), lambda m: commit_detail(m.group(1), m.group(2))),
    (re.compile(r"/api/projects/([^/]+)/runs/(\d+)/transcript"), lambda m: transcript(m.group(1), int(m.group(2)))),
    (re.compile(r"/api/projects/([^/]+)/runs/(\d+)/shots"), lambda m: shots(m.group(1), int(m.group(2)))),
]


def device_action(path: str) -> dict:
    """Local-port device endpoints (the LAN port refuses them before getting here)."""
    if path == "/api/devices/pair-code":
        return {"code": devices.new_pairing_code(300), "expires_in": 300}
    if path == "/api/devices/revoke-all":
        return {"ok": True, "revoked": devices.revoke_all()}
    m = re.fullmatch(r"/api/devices/([0-9a-f]+)/revoke", path)
    if m:
        if not devices.revoke(m.group(1)):
            raise ApiError(HTTPStatus.NOT_FOUND, "no such device")
        return {"ok": True}
    raise ApiError(HTTPStatus.NOT_FOUND, "not found")


SHOT_FILE = re.compile(r"/api/projects/([^/]+)/runs/(\d+)/shots/([^/]+)")


COOKIE = "koi_device"
class LanConfig:
    """Settings of the LAN listener: exact allowed Host values, cookie lifetime, `secure` cookie flag."""

    def __init__(self, port: int, hosts, host: str = "0.0.0.0", ttl_days: float = 30, secure: bool = False,
                 limiter: "devices.RateLimiter | None" = None):
        self.port, self.host, self.ttl_days, self.secure = port, host, ttl_days, secure
        self.hosts = {h.strip().lower() for h in hosts if h and h.strip()}
        self.limiter = limiter or devices.RateLimiter()

    @classmethod
    def from_env(cls) -> "LanConfig | None":
        raw = os.environ.get("KOI_LAN_PORT", "").strip()
        if not raw.isdigit() or int(raw) == 0:
            return None
        days = os.environ.get("KOI_DEVICE_DAYS", "").strip()
        return cls(int(raw), os.environ.get("KOI_LAN_HOSTS", "").split(","),
                   ttl_days=int(days) if days.isdigit() and int(days) > 0 else 30)


def make_handler(token: str, lan: "LanConfig | None" = None):
    # Two listeners share this handler. The LOCAL port (7777, published on 127.0.0.1 only) needs no login but
    # insists on a localhost Host header. The LAN port (7778, published on LAN addresses only) ALWAYS needs a
    # device cookie: Docker hides peer IPs and a LAN attacker can forge `Host: localhost`, so neither can
    # be trusted to tell "local" from "LAN". Which port took the request is the only trustworthy signal.
    class Handler(BaseHTTPRequestHandler):
        server_version = f"koi/{__version__}"

        def log_message(self, fmt, *args):  # quiet: only errors
            pass

        def _send(self, status: int, body: bytes, ctype: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            if self._cookie:
                self.send_header("Set-Cookie", self._cookie)
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline';"
                             " img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, data) -> None:
            self._send(status, json.dumps(data).encode(), "application/json")

        def _local_host(self) -> bool:
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
            return host in ALLOWED_HOSTS

        def _device(self):
            c = SimpleCookie()
            try:
                c.load(self.headers.get("Cookie") or "")
            except Exception:
                return None
            return devices.check(c[COOKIE].value) if COOKIE in c else None

        def _lan_host(self) -> bool:
            return (self.headers.get("Host") or "").strip().lower() in lan.hosts

        def _pair(self):
            ip = self.client_address[0]
            if lan.limiter.locked(ip):
                return self._json(429, {"error": "too many attempts, try again later"})
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(min(length, 4096)) or b"{}") if length else {}
                code = body.get("code") if isinstance(body, dict) else None
                label = body.get("label", "") if isinstance(body, dict) else ""
            except (ValueError, TypeError):
                code = label = None
            res = devices.redeem(code, str(label or ""), ttl_days=lan.ttl_days) if isinstance(code, str) else None
            if res is None:
                lan.limiter.fail(ip)
                return self._json(403, {"error": "invalid or expired code"})
            _id, tok = res
            attrs = f"{COOKIE}={tok}; HttpOnly; SameSite=Strict; Path=/; Max-Age={int(lan.ttl_days * 86400)}"
            if lan.secure:
                attrs += "; Secure"
            self._cookie = attrs
            self._json(200, {"ok": True})

        _cookie = None

        def _gate(self, method: str, path: str) -> bool:
            """True when the request was answered here (host/login rules); False to carry on."""
            if lan is None or not getattr(self.server, "koi_lan", False):
                if not self._local_host():
                    self._json(403, {"error": "open the dashboard via http://localhost"})
                    return True
                return False
            if not self._lan_host():
                self._json(403, {"error": "unknown host"})
                return True
            if method == "GET" and path == "/pair":
                self._send(200, (STATIC / "pair.html").read_bytes(), "text/html; charset=utf-8")
                return True
            if method == "GET" and path == "/koi.css":  # static styles, no data: the pair page needs them before pairing
                self._send(200, assets.css_bundle(), "text/css; charset=utf-8")
                return True
            if method == "POST" and path == "/api/pair":
                self._pair()
                return True
            if self._device() is None:
                if method == "GET" and path in ("/", "/index.html"):
                    self.send_response(302)
                    self.send_header("Location", "/pair")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                else:
                    self._json(401, {"error": "pair this device first"})
                return True
            if path.startswith("/api/devices"):  # managing devices is local-only
                self._json(403, {"error": "device management is only available on the local port"})
                return True
            return False

        def do_GET(self):
            path = urlparse(self.path).path
            if self._gate("GET", path):
                return
            try:
                if path in ("/", "/index.html"):
                    html = (STATIC / "index.html").read_text().replace("__KOI_TOKEN__", token)
                    return self._send(200, html.encode(), "text/html; charset=utf-8")
                if path == "/favicon.svg":
                    return self._send(200, (STATIC / "favicon.svg").read_bytes(), "image/svg+xml")
                if path == "/koi.css":  # design system stylesheet (after the pairing gate, so LAN devices need a cookie too)
                    return self._send(200, assets.css_bundle(), "text/css; charset=utf-8")
                if path == "/qr.js":  # client-side QR encoder for the Phone access card (no external requests)
                    return self._send(200, (STATIC / "qr.js").read_bytes(), "text/javascript; charset=utf-8")
                if path == "/app.js":  # the page script bundle (static/js/*), after the pairing gate like /qr.js
                    return self._send(200, assets.js_bundle(), "text/javascript; charset=utf-8")
                m = SHOT_FILE.fullmatch(path)
                if m:
                    body, ctype = shot_file(m.group(1), int(m.group(2)), unquote(m.group(3)))
                    return self._send(200, body, ctype)
                if path == "/api/decisions":
                    q = parse_qs(urlparse(self.path).query)
                    try:
                        lim = int((q.get("limit") or ["30"])[0])
                    except ValueError:
                        lim = 30
                    return self._json(200, decisions_view((q.get("project") or [None])[0], (q.get("ticket") or [None])[0], lim))
                if path == "/api/queue":
                    q = parse_qs(urlparse(self.path).query)
                    return self._json(200, queue_view((q.get("project") or [None])[0]))
                if path == "/api/mcp":
                    q = parse_qs(urlparse(self.path).query)
                    return self._json(200, mcp_view((q.get("project") or [None])[0]))
                for pattern, fn in GETS:
                    m = pattern.fullmatch(path)
                    if m:
                        return self._json(200, fn(m))
                self._json(404, {"error": "not found"})
            except ApiError as e:
                self._json(e.status, {"error": str(e)})
            except Exception as e:
                print(f"[koi dash] GET {path}: {type(e).__name__}: {e}", file=sys.stderr)
                self._json(500, {"error": f"internal error: {type(e).__name__}: {e}"[:300]})

        def do_POST(self):
            path = urlparse(self.path).path
            if self._gate("POST", path):
                return
            try:
                if not hmac.compare_digest(self.headers.get("X-Koi-Token", ""), token):
                    raise ApiError(HTTPStatus.FORBIDDEN, "missing or wrong token")
                length = int(self.headers.get("Content-Length") or 0)
                if length > MAX_BODY:
                    raise ApiError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "too large")
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    body = json.loads(raw or b"{}")
                except json.JSONDecodeError:
                    raise ApiError(HTTPStatus.BAD_REQUEST, "invalid JSON")
                if not isinstance(body, dict):
                    raise ApiError(HTTPStatus.BAD_REQUEST, "expected a JSON object")
                q = parse_qs(urlparse(self.path).query)
                if "project" in q and "project" not in body:
                    body["project"] = q["project"][0]
                self._json(200, device_action(path) if path.startswith("/api/devices/")
                           else post_action(path, body, self.command))
            except ApiError as e:
                self._json(e.status, {"error": str(e), **({"errors": e.errors} if e.errors else {})})
            except SettingsError as e:
                self._json(400, {"error": "some settings were not saved", "errors": e.errors})
            except (ValueError, KeyError) as e:
                self._json(400, {"error": str(e)})
            except Exception as e:
                print(f"[koi dash] POST {path}: {type(e).__name__}: {e}", file=sys.stderr)
                self._json(500, {"error": f"internal error: {type(e).__name__}: {e}"[:300]})

    Handler.do_DELETE = Handler.do_POST
    Handler.do_PUT = Handler.do_POST  # same token check and routes: PUT /api/projects/<n>/workflow, .../roles/NAME
    return Handler


def make_server(host: str = "127.0.0.1", port: int = 7777, token: str | None = None,
                lan: "LanConfig | None" = None) -> ThreadingHTTPServer:
    """The local server; with `lan`, `server.lan_server` is a second (not yet started) server on the LAN port."""
    token = token or secrets.token_urlsafe(24)
    handler = make_handler(token, lan)
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    server.koi_token = token  # type: ignore[attr-defined]
    server.lan_server = None  # type: ignore[attr-defined]
    if lan is not None:
        try:
            ls = ThreadingHTTPServer((lan.host, lan.port), handler)
        except OSError:
            server.server_close()
            raise
        ls.daemon_threads = True
        ls.koi_lan = True  # type: ignore[attr-defined]
        server.lan_server = ls  # type: ignore[attr-defined]
    return server


def serve(host: str = "127.0.0.1", port: int = 7777) -> None:
    lan = LanConfig.from_env()
    server = make_server(host, port, lan=lan)
    if server.lan_server is not None:
        threading.Thread(target=server.lan_server.serve_forever, daemon=True).start()
        print(f"koi dashboard LAN listener on port {lan.port} (device login)", flush=True)
    print(f"koi dashboard on http://{'localhost' if host in ('0.0.0.0', '127.0.0.1') else host}:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
