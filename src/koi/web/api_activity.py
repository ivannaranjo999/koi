"""Dashboard activity views: decisions, human actions, jobs, runs, shots, history (T-351, moved verbatim from server.py)."""

from __future__ import annotations

import datetime as dt
import json
from http import HTTPStatus
from pathlib import Path
from koi import damage_report, human_actions, config as config_mod, feed, gitops, modelstats, needs, overhead, ops, paths, rule_proposals, tool_update
from koi.board import Board, normalize_id
from koi.store import Store
from koi.transcript import render
from koi.web import common
from koi.web.common import _text, ApiError, _iso_local, read_state
from koi.web.api_board import run_row
from koi.web.api_data import data_rows


def decisions_view(project: str | None, ticket: str | None, limit: int) -> dict:
    """Decision records, newest first, each with its plain sentence. Without `project`: all projects (global feed)."""
    limit = max(1, min(limit, 200))
    out = []
    for name in ([project] if project else config_mod.projects()):
        try:
            for d in Store(common.load_project(name).db_path).decisions(normalize_id(ticket) if ticket else None, limit):
                out.append({**d, "project": name, "text": ops.decision_text(d, ticket=False, raw=True), "ts": _iso_local(d["ts"])})
        except Exception:
            if project:
                raise
    out.sort(key=lambda d: d["ts"], reverse=True)
    return {"decisions": out[:limit]}


def actions_view() -> dict:
    """Open human actions across all projects, blocking first (stable: projects, then ticket order), then a
    failed tool update (`kind: tools`), proposed house rules (`kind: rule`) and the DATA rows (`kind: data`), which never block."""
    out, data = [], []
    for name in config_mod.projects():
        try:
            cfg = common.load_project(name)
            for t in Board.for_config(cfg).tickets():
                for a in needs.open_actions(t):
                    out.append({"project": name, "ticket": t.id, "title": t.title, **a,
                                **({"can_apply": human_actions.can_apply(a)} if a.get("setting") else {})})
            data += [{**f, "project": name, "ticket": tool_update.TICKET, "title": "Agent tools", "kind": "tools"}
                     for f in tool_update.failures(cfg)]
            data += [{**p, "project": name, "ticket": rule_proposals.TICKET, "kind": "rule"}
                     for p in rule_proposals.todo_rows(cfg, Store(cfg.db_path))]
        except Exception:
            pass  # an unreadable board must not hide the data rows (or the other projects)
        try:
            data += data_rows(name)
        except Exception:
            continue
    out.sort(key=lambda a: not a.get("blocking"))
    return {"actions": out + data}


def resolve_action(ticket: str, action: str, body: dict, apply: bool = False) -> dict:
    """Mark one open human action done (`apply`: write its setting first). `project` is needed: ticket ids
    repeat across projects."""
    cfg = common.load_project(_text(body, "project"))
    board = Board.for_config(cfg)
    try:
        if ticket.upper() == tool_update.TICKET and not apply:
            tool_update.dismiss(cfg)
            return {"ok": True, "message": "dismissed; the image was not changed"}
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


def _jobs_engine(cfg):
    from koi.engine import Engine
    from koi.notify import Notifier

    store = Store(cfg.db_path)
    return Engine(cfg, store=store, notifier=Notifier(store, cfg.telegram.chat_ids, echo=False), bot=False)


def jobs_view(name: str) -> dict:
    """Idle jobs status (T-166); an empty list when the repo can't be read from here."""
    from koi import routines

    cfg = common.load_project(name)
    try:
        return {"jobs": routines.overview(_jobs_engine(cfg))}
    except Exception:
        return {"jobs": []}


def run_job(name: str, job: str) -> dict:
    from koi import routines

    cfg = common.load_project(name)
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
            rows = Store(common.load_project(name).db_path).recent_sweeps(limit=200)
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
    cfg = common.load_project(name)
    store, tickets = Store(cfg.db_path), Board.for_config(cfg).tickets()
    return modelstats.report(store, cfg, harm=damage_report.harm(cfg, store, tickets),
                             bug_ids={t.id for t in tickets if t.kind == "bug"})


def overhead_view(name: str) -> dict:
    """Overhead of the last 7 days for the dashboard panel; `summary` is null when there is no data."""
    cfg = common.load_project(name)
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=7)).isoformat()
    rep = overhead.report(Store(cfg.db_path), Board.for_config(cfg), since, repo=cfg.repo,
                          work_branch=cfg.git.work_branch)
    return {"summary": overhead.summary(rep), "report": rep, "text": overhead.report_text(rep)}


def _run_stream(name: str, run_id: int) -> tuple:
    """(run, its stream.jsonl); only of a run inside the project's own runs folder."""
    cfg = common.load_project(name)
    r = Store(cfg.db_path).run(run_id)
    if not r:
        raise ApiError(HTTPStatus.NOT_FOUND, "no such run")
    path = Path(r["workdir"] or "") / "out" / "stream.jsonl"
    if cfg.runs_dir.resolve() not in path.resolve().parents:
        raise ApiError(HTTPStatus.FORBIDDEN, "run outside the project")
    return r, path


FEED_ITEMS = 400  # the newest lines of the live view; the raw view and `koi logs` go further back


def run_feed(name: str, run_id: int) -> dict:
    """The run as plain sentences (`koi.feed`), newest last, with its phase and facts."""
    r, path = _run_stream(name, run_id)
    running = r["status"] == "running"
    shown = feed.read(path, running)
    return {**feed.summary(r, shown), "running": running, "items": [i.row() for i in shown.items[-FEED_ITEMS:]],
            "earlier": max(0, len(shown.items) - FEED_ITEMS)}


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


def _read_snapshot(name: str) -> dict | None:
    try:
        data = json.loads(paths.history_json(name).read_text())
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def history(name: str) -> dict:
    """Commits for the History tab: straight from git when the repo is visible (local dashboard),
    otherwise from the supervisor's snapshot (the Docker dashboard mounts only ~/.koi)."""
    cfg = common.load_project(name)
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
    cfg = common.load_project(name)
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
