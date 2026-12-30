"""T-485: a big sample project for looking at koi's output and dashboard. No AI, Docker or network.

`build(home, repo)` fills a koi home with about 60 open tickets, one running agent of two, a slowed session
window, waiting tickets of every kind, a merge queue, a failed deploy, health alerts and events.
`python3 tests/glance_sample.py DIR koi ARGS...` runs a koi command on it, `... DIR serve PORT` the dashboard.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
from pathlib import Path

from koi import autoideas, config as config_mod, deploys, glance, paths, projects, usage
from koi.board import Board
from koi.budget import SubscriptionBudget
from koi.pacing import SESSION_SECONDS, WEEK_SECONDS
from koi.supervisor import state_path
from koi.speed import gate_info_of
from koi.store import Store

# the default line is 70%, so the even pace stands at 13% and 14%
SESSION_USED, SESSION_PASSED, WEEK_USED, WEEK_PASSED = 36, 18.6, 3, 20
STAGES = [("backlog", 14), ("planned", 16), ("in_progress", 3), ("review", 9), ("testing", 5),
          ("ready_to_merge", 6), ("needs_human", 3), ("paused", 4), ("done", 12)]
TITLES = [
    "Run deploys and health checks on the host after every release", "Workflow stage: a ticket waits for approval",
    "Deploys in koi get jobs, koi describe job and koi run job", "Show the merge queue with the reason each ticket waits",
    "Stop every run of a ticket when a person closes or pauses it", "Weekly job that updates the agent CLIs in the image",
    "Count MCP server usage per role and show it in the dashboard", "Explain why koi runs fewer agents than it may",
    "Release projects that have no CHANGELOG.md file yet", "Knowledge sources: agents read an Obsidian vault first",
    "Keep the dashboard usable on a phone screen at 390 pixels", "Retry a full check once when the machine was busy",
]


def usage_text(now: dt.datetime) -> str:
    def at(passed: float, span: int) -> str:
        t = now + dt.timedelta(seconds=span * (1 - passed / 100))
        return f"{t:%b} {t.day}, {t.hour % 12 or 12}:{t:%M}{'am' if t.hour < 12 else 'pm'} (UTC)"

    return ("You are currently using your subscription to power your Claude Code usage\n\n"
            f"Current session: {SESSION_USED}% used \u00b7 resets {at(SESSION_PASSED, SESSION_SECONDS)}\n"
            f"Current week (all models): {WEEK_USED}% used \u00b7 resets {at(WEEK_PASSED, WEEK_SECONDS)}\n")


def _tickets(board: Board) -> dict[str, list[str]]:
    ids: dict[str, list[str]] = {}
    n = 0
    for status, count in STAGES:
        for _ in range(count):
            kind = "bug" if n % 7 == 3 else "feature"
            t = board.create(TITLES[n % len(TITLES)], "", status=status, priority=1 + n % 3, kind=kind)
            ids.setdefault(status, []).append(t.id)
            n += 1
    board.update(ids["needs_human"][0], human_actions=[
        {"id": "A1", "what": "Add the deploy key to the server", "why": "deploys fail without it", "status": "open"}])
    return ids


def _reason(code: str, text: str, clears: str, **data) -> dict:
    return {"code": code, "short": glance.word(code, {"data": data}), "text": text, "clears_when": clears, "tickets": data.pop("tickets", []), "data": data}


def _queue(now: str, ids: dict[str, list[str]]) -> dict:
    run = ids["review"][0]
    groups = [
        ("usage_slow", ids["planned"][:8], _reason("usage_slow", "Session pacing: 1 of 2 agents", "session catches up")),
        ("depends_on", ids["planned"][8:10], _reason("depends_on", f"Waits for {run}", f"{run} is done", tickets=[run], deps=[run])),
        ("same_files", ids["planned"][10:12],
         _reason("same_files", "Same files as tickets in flight", "those tickets merge")),
        ("role_limit", ids["testing"][:3], _reason("role_limit", "Role limit reached: reviewer", "a reviewer is free")),
        ("status:needs_human", ids["needs_human"],
         _reason("status:needs_human", "Needs your answer", "you answer")),
    ]
    waiting = [{"code": code, "word": glance.word(code), "entries": [{"id": i, "reasons": [reason]} for i in group]}
               for code, group, reason in groups]
    line = [{"pos": i + 1, "id": tid, "stage": "merge_check" if i == 0 else "ready_to_merge",
             "text": "merge is being verified" if i == 0 else "one merge lands at a time",
             "blocked_by": [] if i == 0 else [ids["ready_to_merge"][0]],
             "short": glance.line_word("landing" if i == 0 else "waiting_merge", [] if i == 0 else [ids["ready_to_merge"][0]])}
            for i, tid in enumerate(ids["ready_to_merge"])]
    return {"ts": now,
            "now": {"agents_used": 1, "agents_max": 2, "work": [], "changes_at": None,
                    "limit": {"code": "usage_slow", "short": glance.word("usage_slow"), "text": "Session pacing: 1 of 2 agents.", "data": {}}},
            "stages": [{"status": s, "count": len(v), "gates": []} for s, v in ids.items() if s != "done"],
            "running": [{"id": run, "role": "reviewer", "model": "opus", "since": now}],
            "next": [{"rank": i + 1, "id": tid, "tags": ["usage"]} for i, tid in enumerate(ids["review"][1:6])],
            "waiting": waiting, "merge_queue": line, "unexplained": [], "release": []}


def _history(store: Store, ids: dict[str, list[str]]) -> None:
    models = [("opus", 9, 0.92), ("sonnet", 14, 0.78), ("haiku", 6, 0.55)]
    done = ids["done"]
    for model, count, good in models:
        for i in range(count):
            role = ("builder", "reviewer", "uiux")[i % 3]
            rid = store.add_run(done[i % len(done)], role, model, complexity="medium")
            store.update_run(rid, status="finished", outcome="success" if i < count * good else "failed",
                             cost_usd=round(0.15 + i * 0.07, 2), input_tokens=4000 + i * 300, output_tokens=900,
                             cache_read_tokens=60000, num_turns=12 + i, quality=1 if i < count * good else 0)
    rid = store.add_run(ids["review"][0], "reviewer", "opus", complexity="medium")
    store.update_run(rid, status="running")
    kinds = ["run_started", "run_finished", "brain_staged", "merged", "status"]
    for i in range(100):
        tid = done[i % len(done)]
        store.event(kinds[i % len(kinds)], f"{tid} {kinds[i % len(kinds)].replace('_', ' ')}", tid)


def build(home: Path, repo: Path):
    """Fill `home` with the sample and return the project's config. Sets KOI_HOME to `home`."""
    os.environ["KOI_HOME"] = str(home)
    projects.init_project(repo, "shop")
    path = paths.project_config("shop")  # one changed setting beside the template's defaults
    path.write_text(path.read_text().replace("run_timeout_min: 45", "run_timeout_min: 60"))
    cfg = config_mod.load("shop")
    ids = _tickets(Board.for_config(cfg))
    store = Store(cfg.db_path)
    now = dt.datetime.now(dt.timezone.utc)
    stamp = now.isoformat(timespec="seconds")
    _history(store, ids)
    store.set("queue", json.dumps(_queue(stamp, ids)))
    deploys.set_known(store, ["production"])
    deploys.save(store, "production", {"status": "failed", "sha": "c14eff0", "at": stamp,
                                       "detail": "health check returned 502"})
    store.set(autoideas.HEALTH_KEY, json.dumps([
        {"key": "deploy:production", "severity": "doctor",
         "text": "Deploy to production failed: health check returned 502 (fix: koi run job deploy)"},
        {"key": "health:disk", "severity": "overdue", "text": "disk: 91% full (fix: koi cleanup)"}]))

    raw = usage_text(now)
    budget = SubscriptionBudget(cfg, store, fetch=lambda: usage.parse(raw, now))
    gate = budget.gate(fresh=True)
    gi = gate_info_of(gate, 2, 1)
    store.set("sample_usage", raw)
    state = state_path()
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(json.dumps({
        "supervisor": {"running": True, "pid": os.getpid(), "ts": stamp, "updated": stamp},
        "gate": gate.reason, "gate_info": gi, "usage": raw, "usage_ts": stamp,
        "speed": {"running": 1, "max": 2, "windows": gi.get("windows") or []},
        "projects": {cfg.name: {"state": "running", "detail": ""}}}, default=str))
    return cfg


def main(argv: list[str]) -> int:
    from koi import cli

    root, mode, *rest = argv
    root = Path(root).resolve()
    repo, home = root / "repo", root / "home"
    if not repo.exists():
        import subprocess

        repo.mkdir(parents=True)
        for args in (["init", "-q", "-b", "main"], ["-c", "user.name=t", "-c", "user.email=t@example.invalid",
                                                     "commit", "-q", "--allow-empty", "-m", "init"]):
            subprocess.run(["git", *args], cwd=repo, check=True)
    os.environ["KOI_HOME"] = str(home)
    cfg = config_mod.load("shop") if (home / "projects" / "shop").exists() else build(home, repo)
    raw = Store(cfg.db_path).get("sample_usage")
    usage.fetch_raw = lambda *a, **k: raw
    cli._pid_alive = lambda cfg=None: os.getpid()
    if mode == "serve":
        import threading
        import time

        from koi.web import server

        def heartbeat():  # the dashboard calls koi stopped when the state is older than a minute
            while True:
                data = json.loads(state_path().read_text())
                data["supervisor"]["updated"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
                tmp = state_path().with_suffix(".tmp")  # replaced in one step: a page never reads half a file
                tmp.write_text(json.dumps(data))
                tmp.replace(state_path())
                time.sleep(20)

        threading.Thread(target=heartbeat, daemon=True).start()
        server.serve("127.0.0.1", int(rest[0]))
        return 0
    os.chdir(repo)
    return cli.main(["-p", "shop", "--no-input", *rest]) or 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
