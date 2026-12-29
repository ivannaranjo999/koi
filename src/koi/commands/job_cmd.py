"""Routines, deploys and data fetches: `koi get jobs`, `koi describe job NAME` and `koi job run NAME`."""
from __future__ import annotations

import sys

from koi import cli, prompt, textfmt
from koi.things import output


def _jobs_engine(cfg):
    from koi.engine import Engine
    from koi.notify import Notifier
    from koi.store import Store

    store = Store(cfg.db_path)
    return Engine(cfg, store=store, notifier=Notifier(store, echo=False))


def cmd_jobs(args) -> int:
    """`koi job run NAME`; without a verb: what `koi job` can do."""
    from koi import deploy_jobs, routines

    if args.action is None:
        print("The jobs and when they run: koi get jobs\n" + cli._SUBS["job"]._what_to_do(), end="")
        return 0
    e = _jobs_engine(cli._cfg(args))
    if not args.name:
        print("koi job run: which job? (see `koi get jobs`)", file=sys.stderr)
        return 2
    try:
        env = e.cfg.deploy.get(args.name.removeprefix(deploy_jobs.PREFIX)) if deploy_jobs.is_deploy(args.name) else None
        if env and env.after == "release" and not args.yes and prompt.interactive(args) \
                and not prompt.confirm(f"Deploy to {env.name} now?", False):
            print("nothing changed")
            return 1
        res = routines.run(e, args.name, running=bool(cli._pid_alive()))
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


def _find(e, name: str) -> dict | None:
    """The row of one job; None (and says why) when koi has no such job."""
    from koi import deploy_jobs, remote_data_jobs, routines

    row = next((r for r in routines.overview(e) if r["name"] == name), None)
    if row is None:
        why = f"unknown routine {name!r}"
        if deploy_jobs.is_deploy(name) or remote_data_jobs.is_fetch(name):
            known = deploy_jobs.environment if deploy_jobs.is_deploy(name) else remote_data_jobs.source
            try:
                known(e.cfg, name)
            except ValueError as ex:
                why = str(ex)
        print(f"koi: {why} (see `koi get jobs`)", file=sys.stderr)
    return row


def get_jobs(args) -> int:
    from koi import routines
    from koi.views import jobs as view

    e = _jobs_engine(cli._cfg(args))
    if args.name:
        row = _find(e, args.name)
        if row is None:
            return 1
        rows = [row]
    else:
        rows = routines.overview(e)
    if args.output:
        output.show(args.output, rows[0] if args.name else rows, ident=lambda r: r["name"])
        return 0
    if not rows:
        return textfmt.empty("No jobs.")
    print(view.render(rows))
    print(f"\nDetails, schedules and history: koi describe job {args.name or 'NAME'}", file=sys.stderr)
    return 0


def describe_job(args) -> int:
    from koi import routines

    e = _jobs_engine(cli._cfg(args))
    row = _find(e, args.name)
    if row is None:
        return 1
    hist = routines.history(e, args.name)
    if args.output:
        output.show(args.output, {**row, "history": hist})
        return 0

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
