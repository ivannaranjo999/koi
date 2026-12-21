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
    from koi import usage

    u = usage.fetch()
    try:
        cfg = cli._cfg(args)
    except (Exception, SystemExit):  # no project in this folder: show usage without the pace line
        cfg = None
    print(ops.usage_text(u, args.full, cfg))
    return 0 if u else 1


def cmd_cost(args) -> int:
    cfg = cli._cfg(args)
    store, board = cli._stores(cfg)
    if args.overhead:
        import json as _json

        from koi import overhead

        rep = overhead.report(store, board, ops.period_start(args.period).isoformat(), repo=cfg.repo)
        print(_json.dumps(rep, indent=2) if args.json else overhead.report_text(rep))
        return 0
    print(ops.cost_text(cfg, store, board, args.period))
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

    from koi import routines

    e = _jobs_engine(cli._cfg(args))
    if args.action == "run":
        if not args.name:
            print("koi job run: which job? (see `koi job ls`)", file=sys.stderr)
            return 2
        try:
            res = routines.run(e, args.name)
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
            print(f"koi job show: {'which job?' if not args.name else 'unknown routine ' + repr(args.name)} (see `koi job ls`)", file=sys.stderr)
            return 2 if not args.name else 1
        hist = routines.history(e, args.name)
        if args.json:
            print(_json.dumps({**row, "history": hist}, indent=2))
            return 0
        for k in ("name", "title", "kind", "chip", "schedule", "reason", "last_run", "next_run", "last_result", "last_error", "duration_s"):
            print(f"{k + ':':<13} {row.get(k) if row.get(k) is not None else '-'}")
        print("history:" + ("" if hist else " none"))
        for h in hist:
            print(f"  {h['ts'][:19]}  {h['message']}")
        return 0
    if args.json:
        print(_json.dumps(rows, indent=2))
        return 0
    if not rows:
        print("no jobs")
        return 0
    print(f"{'name':<18} {'status':<10} {'schedule':<16} {'last run':<17} {'next run':<17} result")
    for r in rows:
        nxt = "-" if not r["enabled"] else ("running" if r["running"] else (r["next_run"] or "-"))
        last = r["last_run"] or "never"
        res = r["reason"] if not r["enabled"] else (r["last_result"] or "-")
        if r["last_ok"] is False:
            res = "FAILED: " + res
        print(f"{r['name']:<18} {r['chip']:<10} {r['schedule']:<16} {last[:16]:<17} {nxt[:16]:<17} {res}")
    return 0


def cmd_models(args) -> int:
    import json as _json

    from koi import modelstats

    cfg = cli._cfg(args)
    store, _ = cli._stores(cfg)
    rep = modelstats.report(store, cfg)
    if args.role:
        rep = {**rep, "rows": [r for r in rep["rows"] if r["role"] == args.role],
               "picks": [p for p in rep["picks"] if p["role"] == args.role]}
    from koi import overhead

    oh = overhead.report(store, Board.for_config(cfg), ops.period_start("week").isoformat(), repo=cfg.repo)
    if args.json:
        print(_json.dumps({**rep, "overhead": oh}, indent=2))
    else:
        print(modelstats.report_text(rep, args.role))
        print()
        print(overhead.report_text(oh))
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
    for ln in res["split"]:
        print(f"  split: {ln}")
    for ln in res["attention"]:
        print(f"  - {ln}")
    return 0


def cmd_logs(args) -> int:
    from koi.store import Store

    cfg = cli._cfg(args)
    store = Store(cfg.db_path)
    target = args.target
    if not target:
        if not prompt.interactive(args):
            cli._missing("logs", "target")
        runs = store.runs(None, 15)
        if not runs:
            print("no runs yet")
            return 1
        i = prompt.choose("Which run?", [f"#{r['id']}  {r['ticket_id']}  {r['role']}  {r['status']}" for r in runs])
        target = str(runs[i]["id"])
    run = store.run(int(target)) if target.isdigit() else (store.runs(normalize_id(target), 1) or [None])[0]
    if not run:
        print("no such run")
        return 1
    path = Path(run["workdir"]) / "out" / "stream.jsonl"
    from koi.transcript import render

    print(render(path))
    return 0
