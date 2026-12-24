"""Command handlers: koi usage/cost/digest/issues/jobs/models/release/brain/logs."""
from __future__ import annotations

import sys
from pathlib import Path

from koi import ops
from koi import prompt
from koi.board import Board
from koi.board import normalize_id
from koi import cli


def cmd_usage(args) -> int:
    from koi import live_usage, usage

    u = live_usage.corrected(usage.fetch())
    try:
        cfg = cli._cfg(args)
    except (Exception, SystemExit):  # no project in this folder: show usage without the pace line
        cfg = None
    from koi.views import usage as usage_view

    print(usage_view.render(u, cfg, args.full))
    return 0 if u else 1


def cmd_cost(args) -> int:
    cfg = cli._cfg(args)
    store, board = cli._stores(cfg)
    import json as _json

    from koi.views import cost as cost_view

    if args.overhead:
        from koi import overhead

        rep = overhead.report(store, board, ops.period_start(args.period).isoformat(), repo=cfg.repo,
                              work_branch=cfg.git.work_branch)
        print(_json.dumps(rep, indent=2) if args.json else cost_view.overhead(rep, args.all))
        return 0
    d = cost_view.data(cfg, store, board, args.period)
    print(_json.dumps(d, indent=2, default=str) if args.json else cost_view.render(d, args.all))
    return 0


def _digest_usage():
    """The supervisor's last usage reading (state file), or None."""
    import datetime as dt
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


def cmd_digest(args) -> int:
    import datetime as dt

    from koi import digest

    cfg = cli._cfg(args)
    store, board = cli._stores(cfg)
    now = dt.datetime.now(dt.timezone.utc)
    print(digest.render(digest.build(cfg, store, board, now=now, usage=_digest_usage())))
    if args.mark:
        store.set("digest_last", now.isoformat())
    return 0


def cmd_issues(args, provider=None) -> int:
    """`koi system issues sync`: push every ticket to the issue mirror now and wait."""
    from koi.issues import mirror as mirror_mod, setup
    from koi.store import Store

    cfg = cli._cfg(args)
    if cfg.issues.mode != "mirror":
        print("koi system issues sync: issues.mode is off; set `issues.mode: mirror` first (koi config set issues.mode mirror).",
              file=sys.stderr)
        return 1
    if provider is None:
        provider, _found, problem = setup.resolve(cfg)
        if provider is None:
            print(f"koi system issues sync: {problem}", file=sys.stderr)
            return 1
    store = Store(cfg.db_path)
    tickets = cli._stores(cfg)[1].tickets()
    before = {r["ticket_id"]: r for r in store.issue_map_all()}
    m = mirror_mod.Mirror(store, provider, cfg.issues.label_prefix)
    m.resync_all(tickets)
    m.flush(tickets, wait=True, extras=lambda t: {k: t.meta[k] for k in ("branch", "pr") if t.meta.get(k)})
    created = updated = skipped = failed = 0
    for t in tickets:
        old, new = before.get(t.id), store.issue_map_get(t.id)
        if not new or new.get("number") is None or new.get("fail_count"):
            failed += 1
        elif not old or old.get("number") is None:
            created += 1
        elif old.get("last_hash") != new.get("last_hash"):
            updated += 1
        else:
            skipped += 1
    print(f"issues sync: {created} created, {updated} updated, {skipped} unchanged/skipped, {failed} failed")
    if failed:
        print("see `koi logs` / events for the reasons", file=sys.stderr)
    return 1 if failed else 0


def _jobs_engine(cfg):
    from koi.engine import Engine
    from koi.notify import Notifier
    from koi.store import Store

    store = Store(cfg.db_path)
    return Engine(cfg, store=store, notifier=Notifier(store, cfg.telegram.chat_ids, echo=False), bot=False)


def cmd_jobs(args) -> int:
    import json as _json

    from koi import deploy_jobs, remote_data_jobs, routines

    e = _jobs_engine(cli._cfg(args))
    if args.action == "run":
        if not args.name:
            print("koi job run: which job? (see `koi job ls`)", file=sys.stderr)
            return 2
        try:
            env = e.cfg.deploy.get(args.name.removeprefix(deploy_jobs.PREFIX)) if deploy_jobs.is_deploy(args.name) else None
            if env and env.after == "release" and not args.yes and prompt.interactive(args) \
                    and not prompt.confirm(f"Deploy to {env.name} now?", False):
                print("nothing changed")
                return 1
            res = routines.run(e, args.name, running=bool(cli._pid_alive(e.cfg)))
            print(res)
            if res.startswith(f"{args.name}: failed"):
                return 1
        except ValueError as ex:
            print(f"koi job run: {ex}", file=sys.stderr)
            return 1
        except Exception as ex:  # a failing job
            print(f"koi job run: {args.name} failed: {ex}", file=sys.stderr)
            return 1
        return 0
    rows = routines.overview(e)
    if args.action == "show":
        row = next((r for r in rows if r["name"] == args.name), None)
        if row is None:
            if deploy_jobs.is_deploy(args.name) or remote_data_jobs.is_fetch(args.name):
                known = deploy_jobs.environment if deploy_jobs.is_deploy(args.name) else remote_data_jobs.source
                try:
                    known(e.cfg, args.name)
                except ValueError as ex:
                    print(f"koi job show: {ex}", file=sys.stderr)
                    return 1
            print(f"koi job show: {'which job?' if not args.name else 'unknown routine ' + repr(args.name)} (see `koi job ls`)", file=sys.stderr)
            return 2 if not args.name else 1
        hist = routines.history(e, args.name)
        if args.json:
            print(_json.dumps({**row, "history": hist}, indent=2))
            return 0
        from koi import textfmt

        def val(k):
            v = row.get(k)
            if v is None or v == "":
                return "-"
            if k in ("last_run", "next_run"):
                return textfmt.when(v)
            if k == "duration_s":
                return f"{float(v):.0f}s"
            return textfmt.plain(str(v))

        names = {"chip": "Status", "duration_s": "Took"}
        print(textfmt.kv([(names.get(k, k.replace("_", " ").capitalize()), val(k))
                          for k in ("name", "title", "kind", "chip", "schedule", "reason", "last_run", "next_run",
                                    "last_result", "last_error", "duration_s")]))
        if hist:
            print("\n" + textfmt.section("History", textfmt.table(
                ["TIME", "RESULT"], [(textfmt.when(h["ts"]), textfmt.plain(h["message"])) for h in hist], flex=1)))
        return 0
    if args.json:
        print(_json.dumps(rows, indent=2))
        return 0
    from koi import textfmt

    if not rows:
        return textfmt.empty("No jobs.")
    out = []
    for r in rows:
        nxt = "-" if not r["enabled"] else ("running" if r["running"] else textfmt.when(r["next_run"]))
        res = r["reason"] if not r["enabled"] else (r["last_result"] or "-")
        if r["last_ok"] is False:
            res = "FAILED: " + res
        out.append((r["name"], r["chip"], textfmt.when(r["last_run"]) if r["last_run"] else "never", nxt,
                    textfmt.plain(res)))
    print(textfmt.table(["NAME", "STATUS", "LAST RUN", "NEXT RUN", "RESULT"], out, flex=4))
    print("\nSchedules and history: koi job show NAME", file=sys.stderr)
    return 0


def cmd_models(args) -> int:
    import json as _json

    from koi import damage_report, modelstats, quality_cost

    cfg = cli._cfg(args)
    store, board = cli._stores(cfg)
    tickets = board.tickets()
    harm = damage_report.harm(cfg, store, tickets)
    rep = modelstats.report(store, cfg, harm=harm,
                            bug_ids={t.id for t in tickets if t.kind == "bug"})
    rep["damage"] = damage_report.report(cfg, store, tickets)
    rep["quality_bias"] = quality_cost.estimate(store, cfg, harm, role=args.role)
    if args.role:
        rep = {**rep, "rows": [r for r in rep["rows"] if r["role"] == args.role],
               "picks": [p for p in rep["picks"] if p["role"] == args.role],
               "effort": {"rows": [r for r in rep["effort"]["rows"] if r["role"] == args.role],
                          "suggestions": [s for s in rep["effort"]["suggestions"] if s["key"].split(".")[2] == args.role]}}
    from koi import escalation, overhead

    since = ops.period_start("week").isoformat()
    runs = [r for r in overhead._runs(store, since) if args.role in (None, r["role"])]
    escalated = escalation.latest(runs)
    if args.json:
        oh = overhead.report(store, board, since, repo=cfg.repo, work_branch=cfg.git.work_branch)
        print(_json.dumps({**rep, "escalated": escalated, "overhead": oh}, indent=2))
    else:
        from koi.views import cost as cost_view
        from koi.views import models as models_view

        hint = " ".join(["koi", *(["-p", args.project] if getattr(args, "project", None) else []), "models",
                         *(["--role", args.role] if args.role else []), "-a"])
        text = [models_view.render(rep, args.all, hint)]
        if args.all:
            text += [models_view.escalated(escalated, "last 7 days"),
                     cost_view.opus_causes(escalation.opus_causes(runs), "last 7 days")]
        print("\n\n".join(x for x in text if x))
    return 0


def cmd_release(args) -> int:
    from koi.engine import Engine
    from koi.notify import Notifier
    from koi.store import Store

    cfg = cli._cfg_ask(args)
    store = Store(cfg.db_path)
    e = Engine(cfg, store=store, notifier=Notifier(store, cfg.telegram.chat_ids, echo=False), bot=False)
    text = e.release_text(args.version, by="cli")
    print(text)
    if not text.startswith("released"):
        return 1
    g = cfg.git
    if g.self_update and g.work_branch != g.release_branch and cli._pid_alive(cfg):
        tag = text.split()[-1]
        if e.self_updated:
            from koi.supervisor import submit_request

            submit_request("self_update", project=cfg.name, tag=tag)
            print(f"koi will restart on {tag} in a few seconds")
        else:
            print("koi did not restart: its checkout is not on the release branch at the release; update it by hand")
    return 0


def cmd_brain(args) -> int:
    from koi.engine import Engine
    from koi.notify import Notifier
    from koi.store import Store

    cfg = cli._cfg(args)
    store = Store(cfg.db_path)
    e = Engine(cfg, store=store, notifier=Notifier(store, cfg.telegram.chat_ids, echo=False), bot=False)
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


def _run_list(store, target: str | None, limit: int) -> int:
    """`koi logs --list`: recent runs, newest first (of one ticket when given)."""
    from koi import textfmt

    rows = store.runs(normalize_id(target) if target else None, max(1, limit))
    if not rows:
        return textfmt.empty(f"No runs of {normalize_id(target)} yet." if target else "No runs yet.")
    print(textfmt.table(["RUN", "TICKET", "ROLE", "STATUS", "COST", "STARTED"],
                        [(r["id"], r["ticket_id"], r["role"], f"{r['status']}, {r['outcome'] or '-'}",
                          textfmt.usd(r["cost_usd"]), textfmt.when(r["started_at"])) for r in rows], right=[0, 4]))
    return 0


def cmd_logs(args) -> int:
    from koi.store import Store

    cfg = cli._cfg(args)
    store = Store(cfg.db_path)
    target = args.target
    if args.events:
        from koi import textfmt
        from koi.views import events

        text = events.full(store, max(1, args.limit), normalize_id(target) if target else None)
        if not text:
            return textfmt.empty("No events yet.")
        print(text)
        return 0
    if args.list:
        return _run_list(store, target, args.limit)
    if not target:
        if not prompt.interactive(args):
            cli._missing("logs", "target")
        runs = store.runs(None, 15)
        if not runs:
            print("koi: no runs yet", file=sys.stderr)
            return 1
        i = prompt.choose("Which run?", [f"{r['id']}  {r['ticket_id']}  {r['role']}  {r['status']}" for r in runs])
        target = str(runs[i]["id"])
    run = store.run(int(target)) if target.isdigit() else (store.runs(normalize_id(target), 1) or [None])[0]
    if not run:
        print(f"koi: no run {target}", file=sys.stderr)
        return 1
    path = Path(run["workdir"]) / "out" / "stream.jsonl"
    from koi.textfmt import kv, usd, when

    if not args.raw:
        from koi import feed

        shown = feed.read(path, running=run["status"] == "running")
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
