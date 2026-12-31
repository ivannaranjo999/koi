"""Command handlers: `koi get|describe` of usage, cost, models, digest and release, koi create release, and koi brain/logs."""
from __future__ import annotations

import dataclasses
import datetime as dt
import sys
from pathlib import Path

from koi import ops_cost, ops_status
from koi import prompt
from koi import textfmt
from koi.board import Board
from koi import cli
from koi.commands import daemon
from koi.things import output


def get_usage(args) -> int:
    from koi import live_usage, usage

    u = live_usage.corrected(usage.fetch())
    try:
        cfg = cli._cfg(args)
    except (Exception, SystemExit):  # no project in this folder: show usage without the pace line
        cfg = None
    from koi.views import usage as usage_view

    if args.output and u:
        output.show(args.output, usage_view.windows(u, cfg))
    else:
        print(usage_view.render(u, cfg, args.full), file=sys.stderr if args.output else sys.stdout)
    return 0 if u else 1


def describe_usage(args) -> int:
    """Why koi runs fewer agents. It is about the whole koi: no project needed."""
    from koi.views import why

    try:
        name = cli._cfg(args).name
    except SystemExit:
        if args.project:
            raise
        name = None
    print(why.usage(name, bool(cli._pid_alive()), daemon._gate_info(), daemon._speed_facts()))
    return 0


def get_cost(args) -> int:
    from koi.views import cost as cost_view

    cfg = cli._cfg(args)
    store, board = cli._stores(cfg)
    d = cost_view.data(cfg, store, board, args.period)
    if args.output:
        output.show(args.output, d)
    else:
        print(cost_view.render(d, args.all))
    return 0


def describe_cost(args) -> int:
    from koi import overhead
    from koi.views import cost as cost_view

    cfg = cli._cfg(args)
    store, board = cli._stores(cfg)
    rep = overhead.report(store, board, ops_cost.period_start(args.period).isoformat(), repo=cfg.repo,
                          work_branch=cfg.git.work_branch)
    if args.output:
        output.show(args.output, rep)
    else:
        print(cost_view.overhead(rep, args.all))
    return 0


def _digest_usage():
    """The supervisor's last usage reading (state file), or None."""
    import json as _json

    from koi.supervisor import state_path
    from koi.usage import Usage, Window

    try:
        raw = _json.loads(state_path().read_text()).get("usage")
        ws = [Window(float(w["pct"]), dt.datetime.fromisoformat(w["resets"]) if w.get("resets") else None)
              for w in raw["windows"]]
        names = [w["name"] for w in raw["windows"]]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return Usage(session=next((w for w, n in zip(ws, names) if n == "session"), None),
                 weeks=[w for w, n in zip(ws, names) if n == "week"], subscription=True)


def _digest(args, now):
    """(the digest of what happened up to now, the store)."""
    from koi import digest

    from koi.commands import daemon

    cfg = cli._cfg(args)
    store, board = cli._stores(cfg)
    return digest.build(cfg, store, board, now=now, usage=_digest_usage(), alive=bool(cli._pid_alive()),
                        gate_info=daemon._gate_info(), facts=daemon._speed_facts(),
                        others=daemon._other_queues([cfg.name])), store


def get_digest(args) -> int:
    """Writes nothing: the next digest still starts where this one does."""
    from koi import digest

    d, _ = _digest(args, dt.datetime.now(dt.timezone.utc))
    if args.output:
        output.show(args.output, dataclasses.asdict(d))
    else:
        print(digest.render(d, textfmt.symbols()))
    return 0


def run_digest(args) -> int:
    """`koi run digest`: print it and make now the start of the next one."""
    from koi import digest

    now = dt.datetime.now(dt.timezone.utc)
    d, store = _digest(args, now)
    print(digest.render(d, textfmt.symbols()))
    store.set("digest_last", now.isoformat())
    return 0


def get_release(args) -> int:
    from koi.views.ticket import release_info, release_text, release_waiting

    cfg = cli._cfg(args)
    store, board = cli._stores(cfg)
    limit = max(1, args.limit)
    if args.output:
        output.show(args.output, {**release_info(cfg, store, board), "decisions": ops_status.kind_decisions(store, "release", limit)})
        return 0
    print(release_waiting(cfg, store, board) + "\n")
    print(release_text(store, limit))
    return 0


def describe_release(args) -> int:
    store, _ = cli._stores(cli._cfg(args))
    print(ops_status.decisions_text(store, None, max(1, args.limit), kind="release"))
    return 0


def get_models(args) -> int:
    from koi import build_compare, damage_report, modelstats, quality_cost

    cfg = cli._cfg(args)
    store, board = cli._stores(cfg)
    tickets = board.tickets()
    harm = damage_report.harm(cfg, store, tickets)
    rep = modelstats.report(store, cfg, harm=harm,
                            bug_ids={t.id for t in tickets if t.kind == "bug"})
    rep["damage"] = damage_report.report(cfg, store, tickets)
    rep["quality_bias"] = quality_cost.estimate(store, cfg, harm, role=args.role)
    if args.role in (None, "builder"):
        rep["builds"] = build_compare.report(cfg, store, tickets)
    if args.role:
        rep = {**rep, "rows": [r for r in rep["rows"] if r["role"] == args.role],
               "picks": [p for p in rep["picks"] if p["role"] == args.role],
               "effort": {"rows": [r for r in rep["effort"]["rows"] if r["role"] == args.role],
                          "suggestions": [s for s in rep["effort"]["suggestions"] if s["key"].split(".")[2] == args.role]}}
    from koi import escalation, overhead

    since = ops_cost.period_start("week").isoformat()
    runs = [r for r in overhead._runs(store, since) if args.role in (None, r["role"])]
    escalated = escalation.latest(runs)
    if args.output:
        oh = overhead.report(store, board, since, repo=cfg.repo, work_branch=cfg.git.work_branch)
        output.show(args.output, {**rep, "escalated": escalated, "overhead": oh})
    else:
        from koi.views import cost as cost_view
        from koi.views import models as models_view

        hint = " ".join(["koi", *(["-p", args.project] if getattr(args, "project", None) else []), "get", "models",
                         *([args.role] if args.role else []), "-a"])
        text = [models_view.render(rep, args.all, hint)]
        if args.all:
            text += [models_view.escalated(escalated, "last 7 days"),
                     cost_view.opus_causes(escalation.opus_causes(runs), "last 7 days")]
        print("\n\n".join(x for x in text if x))
    return 0


def create_release(args) -> int:
    from koi.engine import Engine
    from koi.notify import Notifier
    from koi.store import Store

    cfg = cli._cfg_ask(args)
    store = Store(cfg.db_path)
    e = Engine(cfg, store=store, notifier=Notifier(store, echo=False))
    text = e.release_text(args.version, by="cli")
    print(text)
    if not text.startswith("released"):
        return 1
    g = cfg.git
    if g.self_update and g.work_branch != g.release_branch and cli._pid_alive():
        tag = text.split()[-1]
        if e.self_updated:
            from koi.supervisor_parts.state_file import submit_request

            submit_request("self_update", project=cfg.name, tag=tag)
            print(f"koi will restart on {tag} in a few seconds")
        else:
            print("koi did not restart: its checkout is not on the release branch at the release; update it by hand")
    return 0


def run_brain(args) -> int:
    from koi.engine import Engine
    from koi.notify import Notifier
    from koi.store import Store

    cfg = cli._cfg(args)
    store = Store(cfg.db_path)
    e = Engine(cfg, store=store, notifier=Notifier(store, echo=False))
    if not cfg.brain.enabled:
        print("the brain is disabled (brain.enabled: false)")
        return 1
    res = e.brain_housekeeping(force=True)
    if res is None:
        print("brain maintenance failed; see `koi logs` (brain_error)")
        return 1
    print(f"fixed {len(res['fixed'])}, split {len(res['split'])}, skeleton areas rewritten {len(res['skeleton'])}, "
          f"needs attention {len(res['attention'])}")
    for ln in res["fixed"]:
        print(f"  fixed: {ln}")
    for ln in res["split"]:
        print(f"  split: {ln}")
    for ln in res["attention"]:
        print(f"  - {ln}")
    return 0


def cmd_logs(args) -> int:
    from koi.store import Store

    cfg = cli._cfg(args)
    store = Store(cfg.db_path)
    target, find = args.target, Board.for_config(cfg).resolve
    if args.events:
        from koi import textfmt
        from koi.views import events

        text = events.full(store, max(1, args.limit), find(target) if target else None)
        if not text:
            return textfmt.empty("No events yet.")
        print(text)
        return 0
    if not target:
        if not prompt.interactive(args):
            cli._missing("logs", "target")
        runs = store.runs(None, 15)
        if not runs:
            print("koi: no runs yet", file=sys.stderr)
            return 1
        i = prompt.choose("Which run?", [f"{r['id']}  {r['ticket_id']}  {r['role']}  {r['status']}" for r in runs])
        target = str(runs[i]["id"])
    run = store.run(int(target)) if target.isdigit() else (store.runs(find(target), 1) or [None])[0]
    if not run:
        print(f"koi: no run {target}", file=sys.stderr)
        return 1
    path = Path(run["workdir"]) / "out" / "stream.jsonl"
    from koi.textfmt import kv, usd, when

    if not args.raw:
        from koi import feed

        shown = feed.read(path, running=run["status"] == "running", role=run["role"])
        head = feed.summary(run, shown)
        print(kv([("Run", run["id"]), ("Now" if run["status"] == "running" else "Status", head["phase"]), *head["facts"],
                  ("Started", when(run["started_at"]))]) + "\n")
        print(feed.render(shown, run["id"], full=args.full))
        return 0
    from koi.transcript import render

    print(kv([("Run", run["id"]), ("Ticket", run["ticket_id"]), ("Role", run["role"]), ("Model", run["model"] or "-"),
              ("Status", f"{run['status']}, {run['outcome'] or '-'}"), ("Cost", usd(run["cost_usd"])),
              ("Started", when(run["started_at"])), ("Ended", when(run["ended_at"]))]) + "\n")
    print(render(path, full=args.full))
    return 0
