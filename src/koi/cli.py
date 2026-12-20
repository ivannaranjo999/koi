"""The `koi` command."""

from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

from koi import __version__, coauthor, config as config_mod, human_actions, ops, paths, prompt
from koi import workflow as w
from koi.board import STATUSES, Board, normalize_id

_SUBS: dict = {}  # subcommand name -> its parser (so a missing argument gives today's usage error)
HINT = "Run without arguments in a terminal to be asked for them (see --no-input)."


def _missing(name: str, what: str) -> None:
    """Fail exactly like argparse does for a required argument (usage text, exit code 2)."""
    _SUBS[name].error(f"the following arguments are required: {what}")


def _cfg(args) -> config_mod.Config:
    return config_mod.find_project(getattr(args, "project", None))


def _pid_alive(cfg=None) -> int | None:
    """The supervisor's pid (one `koi up` for all projects), if it is running."""
    from koi.migrate import old_pid_path
    from koi.supervisor import pid_path

    # old_pid_path: a koi started before the ~/.koi layout migration, so `koi down` can stop it
    for path in (pid_path(), getattr(cfg, "pid_path", None), old_pid_path()):
        if not path:
            continue
        try:
            pid = int(path.read_text().strip())
            if pid == os.getpid():  # after a self-update koi exec()s itself and keeps its pid
                continue
            os.kill(pid, 0)
            return pid
        except (OSError, ValueError):
            continue
    return None


# ---------------------------------------------------------------- commands
def _add_project(args, repo_arg: str | None) -> Path | None:
    """Shared by `koi init` and `koi project add`: ask (in a terminal), create, check, print NEXT STEPS."""
    from koi import projects, wizard

    if repo_arg is None and args.cmd == "project" and prompt.interactive(args) and not args.yes:
        # Without a terminal (or with --yes) the current directory is used, as before.
        here = Path.cwd()
        repo_arg = prompt.ask("Path of the git repository", str(here) if (here / ".git").exists() else "")
        if not repo_arg:
            print("koi: no path given", file=sys.stderr)
            return None
    repo = Path(repo_arg or ".").expanduser().resolve()
    name, auto_merge, verify, branch, runner = args.name, args.auto_merge, args.verify, args.branch, args.runner
    interactive = prompt.interactive(args) and not args.yes
    if not (repo / ".git").exists():
        print(f"koi: {repo} is not a git repository", file=sys.stderr)
        return None
    from koi import detect

    found = detect.detect(repo)
    print("Detected:")
    print("\n".join("  " + ln for ln in detect.summary_lines(found)))
    if not found.docker:
        print(detect.LOCAL_NOTE)
    if branch is None:
        branch = found.base_branch
    if verify is None and not interactive:
        verify = found.verify_command
    if interactive:
        print("A few quick questions (Enter accepts the answer in brackets).")
        if name is None:
            while True:
                name = wizard.ask("Project name", repo.name)
                try:
                    projects.check_name(name)
                    break
                except projects.ProjectError as e:
                    print(f"  {e}")
        if not auto_merge:
            auto_merge = wizard.ask_yes_no("Merge by itself after review and tests?", False)
        if verify is None:
            guess = found.verify_command or ""
            verify = wizard.ask("Test command to verify merges (empty = none)", guess) or None
        if args.branch is None:
            branch = wizard.ask("Release branch (work happens on a separate dev branch)", branch)
        if runner is None:
            while True:
                runner = wizard.ask("Runner: docker (isolated) or local", found.runner)
                if runner in ("docker", "local"):
                    break
                print("  please answer docker or local")
    try:
        pdir = projects.init_project(repo, name, args.billing, runner or found.runner, auto_merge, verify, branch,
                                     **({"work_branch": found.work_branch} if found.work_branch else {}))
    except projects.ProjectError as e:
        print(f"koi: {e}", file=sys.stderr)
        return None
    print(f"\nCreated koi project {pdir.name!r}\n  config: {paths.project_config(pdir.name)}\n"
          f"  secrets: {paths.secrets_env()} (shared), {paths.project_env(pdir.name)} (this project)\n"
          f"  board: {pdir / 'board'}")
    wizard.report(pdir, bool(_pid_alive()))
    return pdir


def cmd_init(args) -> int:
    return 0 if _add_project(args, args.repo) else 1


def cmd_up(args) -> int:
    from koi import supervisor

    pid = _pid_alive()
    if pid:
        print(f"koi is already running (pid {pid}). It runs every project; `koi status` shows them.")
        return 1
    gcfg = config_mod.load_global()
    only = [args.project] if args.project else None
    if args.detach:
        log = paths.log_file()
        log.parent.mkdir(parents=True, exist_ok=True)
        cmd = [sys.executable, "-m", "koi"] + (["-p", args.project] if args.project else []) + ["up"]
        with open(log, "ab") as fh:
            proc = subprocess.Popen(cmd, stdout=fh, stderr=fh, stdin=subprocess.DEVNULL, start_new_session=True)
        print(f"koi is up (pid {proc.pid}); log: {log}")
        if gcfg.dashboard:  # the background process starts it; only one place may, or they race
            print(f"dashboard: http://localhost:{gcfg.dashboard_port} (starting)")
        return 0
    if gcfg.dashboard and not os.environ.get("KOI_NO_DASH"):
        _start_dashboard(gcfg, quiet=bool(os.environ.get("KOI_RESTARTED")))
    sup = supervisor.Supervisor(only=only, gcfg=gcfg)
    if args.once:
        sup.refresh_projects()
        sup.tick()
        return 0
    code = sup.run_forever()
    if code == supervisor.RESTART_EXIT:  # koi merged an update to itself: start the new code in this process
        os.environ["KOI_RESTARTED"] = "1"
        os.execv(sys.executable, [sys.executable, "-m", "koi", *sys.argv[1:]])
    return code


def cmd_service(args) -> int:
    from koi import service

    if args.action == "install":
        return service.install(start=not args.no_start, running_pid=_pid_alive())
    if args.action == "uninstall":
        return service.uninstall()
    return service.status()


def _start_dashboard(gcfg, quiet: bool = False) -> None:
    from koi import dashboard

    try:
        url = dashboard.ensure(gcfg)
        if not quiet:
            print(f"dashboard: {url}")
    except Exception as e:  # docker missing or not running: koi still works without the dashboard
        print(f"dashboard not started: {e}", file=sys.stderr)


def _stop_dashboard() -> None:
    """The dashboard follows koi: `koi down` stops it too. Docker missing or failing never fails `koi down`."""
    from koi import dashboard

    try:
        if dashboard.stop():
            print("dashboard stopped (`koi up` or `koi dash` starts it again)")
    except Exception as e:
        print(f"dashboard not stopped: {e}", file=sys.stderr)


def cmd_down(args) -> int:
    pid = _pid_alive()
    if not pid:
        print("koi is not running")
        _stop_dashboard()
        return 0
    os.kill(pid, signal.SIGTERM)
    for _ in range(120):
        if not _pid_alive():
            print("koi stopped")
            _stop_dashboard()
            return 0
        time.sleep(0.5)
    print(f"koi (pid {pid}) is still stopping its runs; check `koi status`")
    return 1


def _dash_lan_info(gcfg) -> list[str]:
    from koi import dashboard

    return dashboard.lan_urls(gcfg, dashboard.lan_addresses(gcfg))


def cmd_dash(args) -> int:
    from koi import dashboard, devices, settings

    sub = getattr(args, "dash_cmd", None)
    gcfg = config_mod.load_global()
    if sub == "devices":
        rows = devices.list_devices()
        if not rows:
            print("no paired devices")
        for d in rows:
            print(f"{d.get('id')}  {d.get('label') or '(no name)'}  expires {time.strftime('%Y-%m-%d', time.localtime(d.get('expires') or 0))}")
        return 0
    if sub == "revoke":
        if args.all:
            print(f"revoked {devices.revoke_all()} device(s)")
            return 0
        if not args.id:
            print("koi: give a device ID or --all (see `koi dash devices`)", file=sys.stderr)
            return 2
        if devices.revoke(args.id):
            print(f"revoked {args.id}")
            return 0
        print(f"koi: no device {args.id}", file=sys.stderr)
        return 1
    if sub == "pair":
        if not gcfg.dashboard_lan:
            print("koi: the dashboard is not on the local network. Run `koi dash --lan` first.", file=sys.stderr)
            return 1
        return _dash_pair(gcfg)
    if args.stop:
        print("dashboard stopped" if dashboard.stop() else "dashboard was not running")
        return 0
    if args.serve or args.local:
        from koi.web.server import serve

        serve(args.host, args.port or gcfg.dashboard_port)
        return 0
    if args.lan or args.no_lan:
        if args.lan and args.no_lan:
            print("koi: use --lan or --no-lan, not both", file=sys.stderr)
            return 2
        try:
            settings.set_value("global", None, "dashboard_lan", bool(args.lan))
        except Exception as e:
            print(f"koi: could not save the setting: {e}", file=sys.stderr)
            return 1
        gcfg = config_mod.load_global()
    try:
        print(f"dashboard: {dashboard.ensure(gcfg)}")
    except Exception as e:
        print(f"koi: {e}\nTip: `koi dash --local` runs it without Docker.", file=sys.stderr)
        return 1
    if args.lan:
        print("Reachable on your local network over plain HTTP (not encrypted); use a network you trust.")
        return _dash_pair(gcfg)
    if args.no_lan:
        print("dashboard is on this computer only again (paired devices keep their entries; revoke with `koi dash revoke --all`)")
    return 0


def _dash_pair(gcfg) -> int:
    from koi import devices

    try:
        urls = _dash_lan_info(gcfg)
    except RuntimeError as e:
        print(f"koi: {e}", file=sys.stderr)
        return 1
    code = devices.new_pairing_code(300)
    print("open on your phone: " + "  or  ".join(u + "/pair" for u in urls))
    print(f"pairing code: {code}  (valid 5 minutes, one use)")
    return 0


def cmd_project(args) -> int:
    from koi import projects

    if args.action == "list":
        import json

        from koi.supervisor import state_path

        try:
            states = json.loads(state_path().read_text()).get("projects", {}) if _pid_alive() else {}
        except (OSError, ValueError):
            states = {}
        rows = config_mod.projects()
        if not rows:
            print("no projects yet: `koi project new NAME --idea \"...\"` or `koi init` in a repo")
        for name in rows:
            try:
                cfg = config_mod.load(name)
                st = states.get(cfg.name, {})
                print(f"  {cfg.name:<20} {st.get('state', 'stopped' if not _pid_alive() else '?'):<9} "
                      f"{'auto-merge' if cfg.git.auto_merge else 'you merge':<10} {cfg.repo}")
            except Exception as e:
                print(f"  {name:<20} error: {e}")
        return 0
    try:
        if args.action == "new":
            if args.target is None:
                if not prompt.interactive(args):
                    _missing("project", "target")
                while True:
                    args.target = prompt.ask("Project name")
                    try:
                        projects.check_name(args.target)
                        break
                    except projects.ProjectError as e:
                        print(f"  {e}")
                if args.idea is None:
                    args.idea = prompt.ask_multiline("First idea for the planner (empty = none)") or None
            pdir = projects.new_project(args.target, args.idea, auto_merge=not args.no_auto_merge)
            print(f"created {pdir.name}: repo {config_mod.load(pdir.name).repo}"
                  + (" · idea queued for the planner" if args.idea else ""))
            from koi import wizard

            wizard.report(pdir, bool(_pid_alive()))
        else:
            args.billing = "subscription"
            return 0 if _add_project(args, args.target) else 1
    except projects.ProjectError as e:
        print(f"koi: {e}", file=sys.stderr)
        return 1
    if _pid_alive():
        print("the running koi picks it up within a few seconds")
    return 0


def _stores(cfg):
    from koi.store import Store

    return Store(cfg.db_path), Board.for_config(cfg)


def _gate_info():
    """`gate_info` from the supervisor's state.json while it runs; None when missing, old or stale."""
    import json

    try:
        data = json.loads(paths.state_json().read_text())
    except (OSError, ValueError):
        return None
    info = data.get("gate_info") if isinstance(data, dict) else None
    return info if isinstance(info, dict) and (data.get("supervisor") or {}).get("running") and _pid_alive() else None


def _speed_facts():
    """`speed` facts (T-299) from the supervisor's state.json while it runs; None otherwise."""
    import json

    try:
        data = json.loads(paths.state_json().read_text())
    except (OSError, ValueError):
        return None
    sp = data.get("speed") if isinstance(data, dict) else None
    return sp if isinstance(sp, dict) and (data.get("supervisor") or {}).get("running") and _pid_alive() else None


def cmd_status(args) -> int:
    if not args.project and len(config_mod.projects()) > 1:
        try:
            config_mod.find_project(None)  # inside a project's repo: show just that one
        except SystemExit:
            gi, sp, alive = _gate_info(), _speed_facts(), bool(_pid_alive())
            for name in config_mod.projects():
                cfg = config_mod.load(name)
                store, board = _stores(cfg)
                print(ops.status_text(cfg, store, board, alive, args.all, usage=_digest_usage(), gate_info=gi,
                                      speed=sp, show_speed=False) + "\n")
            if alive:  # the sentence is about the whole koi: once, not under every project (T-299)
                print("Speed (all projects): " + ops.all_projects_speed(gi, sp))
            return 0
    cfg = _cfg(args)
    store, board = _stores(cfg)
    print(ops.status_text(cfg, store, board, bool(_pid_alive()), args.all, usage=_digest_usage(), gate_info=_gate_info(), speed=_speed_facts()))
    return 0


def _cfg_ask(args) -> config_mod.Config:
    """Like _cfg, but in a terminal with several projects and no clue which one, let the user pick."""
    if prompt.interactive(args) and not args.project and not os.environ.get("KOI_PROJECT"):
        rows = config_mod.projects()
        if len(rows) > 1:
            try:
                return config_mod.find_project(None)
            except SystemExit:
                cfgs = [config_mod.load(r) for r in rows]
                i = prompt.choose("Which project?", [f"{c.name}  ({c.repo})" for c in cfgs])
                return cfgs[i]
    return _cfg(args)


def _idea_flow(args) -> tuple[str, str | None, int] | None:
    while True:
        title = prompt.ask("Title (one line)")
        if title:
            break
        print("  a title is needed")
    details = args.details
    if details is None:
        details = prompt.ask_multiline("Details") or None
    while True:
        pr = prompt.ask("Priority 1-5 (1 = most urgent)", str(args.priority))
        if pr.isdigit() and 1 <= int(pr) <= 5:
            break
        print("  please enter a number from 1 to 5")
    priority = int(pr)
    if priority != 1 and prompt.confirm("Urgent? (makes it priority 1)", False):
        priority = 1
    print(f"\nSummary:\n  title:    {title}\n  priority: {priority}\n  details:  "
          + (details.replace("\n", "\n            ") if details else "(none)"))
    if not prompt.confirm("Create it?", True):
        return None
    return title, details, priority


def cmd_goal(args) -> int:
    if args.text:
        cfg = _cfg(args)
        print(ops.create_goal(Board(cfg.board_dir), " ".join(args.text), args.details, args.priority,
                              kind="bug" if args.bug else "feature",
                              requested_by=coauthor.local_identity(cfg.repo)))
        return 0
    if not prompt.interactive(args):
        _missing(args.cmd, "text")
    cfg = _cfg_ask(args)
    made = _idea_flow(args)
    if made is None:
        print("nothing created")
        return 1
    title, details, priority = made
    print(ops.create_goal(Board(cfg.board_dir), title, details, priority, kind="bug" if args.bug else "feature",
                          requested_by=coauthor.local_identity(cfg.repo)))
    return 0


def cmd_new(args) -> int:
    cfg = _cfg(args)
    body = Path(args.body_file).read_text() if args.body_file else ""
    deps = [normalize_id(d) for d in args.depends.split(",")] if args.depends else []
    t = Board(cfg.board_dir).create(" ".join(args.title), body, status=args.status, role=args.role,
                                    priority=args.priority, depends_on=deps,
                                    **({"hotfix": True} if args.hotfix else {}))
    print(f"{t.id} created [{t.status}] {t.path}")
    return 0


def _pick_ticket(args, board: Board, name: str, skip=(), first=()) -> str | None:
    """The ticket id from args, or (in a terminal) one picked from a list. None = nothing to pick."""
    if args.id:
        return args.id
    if not prompt.interactive(args):
        _missing(name, "id")
    ts = [t for t in board.tickets() if t.status not in skip]
    ts.sort(key=lambda t: (t.status not in first, t.number))
    if not ts:
        print("no tickets to pick from")
        return None
    i = prompt.choose("Which ticket?", [f"{t.id}  {t.status:<12} {t.title}" for t in ts])
    return ts[i].id


def cmd_show(args) -> int:
    cfg = _cfg(args)
    store, board = _stores(cfg)
    tid = _pick_ticket(args, board, "show")
    if tid is None:
        return 1
    print(ops.show_text(cfg, board, store, tid))
    return 0


def cmd_why(args) -> int:
    cfg = _cfg(args)
    store, board = _stores(cfg)
    if (args.id or "").lower() == "release":
        print(ops.decisions_text(store, None, max(1, args.limit), kind="release"))
        return 0
    tid = _pick_ticket(args, board, "why")
    if tid is None:
        return 1
    from koi import overhead
    tid = normalize_id(tid)
    res = overhead.ticket_resolver(store, tid, cfg.limits.max_resolver_runs)
    print(ops.decisions_text(store, tid, max(1, args.limit), resolver=res and res["text"]))
    return 0


def cmd_queue(args) -> int:
    import json

    from koi import queue as queue_mod

    cfg = _cfg(args)
    store, _ = _stores(cfg)
    snap = queue_mod.load(store)
    if snap is None:
        print("No queue yet: koi has not run a tick for this project.")
    else:
        print(json.dumps(snap, indent=2) if args.json else queue_mod.render_text(snap))
    return 0


def cmd_set_status(args, status: str, note: str) -> int:
    cfg = _cfg(args)
    board = Board.for_config(cfg)
    tid = _pick_ticket(args, board, args.cmd, skip=("done",))
    if tid is None:
        return 1
    if status == "done":
        store, board = _stores(cfg)
        print(ops.mark_done(cfg, store, board, tid, note))
    else:
        print(ops.set_status(board, tid, status, note))
    return 0


def cmd_actions(args) -> int:
    board = Board.for_config(_cfg(args))
    if args.action in ("resolve", "apply"):
        apply = args.action == "apply"
        if not args.id or not args.action_id:
            _missing(f"actions {args.action}", "ticket, action id")
        try:
            if apply:
                t = board.get(args.id)
                a = next((x for x in human_actions.actions(t) if str(x["id"]).upper() == args.action_id.upper()), None)
                if a is None:
                    raise KeyError(f"no action {args.action_id!r} on {t.id}")
                scope, value = human_actions.check_setting(a)
                st = a["setting"]
                where = scope + (f" {st['name']}" if st.get("name") else "")
                if not args.yes and not prompt.confirm(f"Set {st['key']} = {value!r} ({where}) and resolve {a['id']}?", False):
                    print("nothing changed")
                    return 1
            print(ops.resolve_human_action(board, args.id, args.action_id, apply=apply))
        except KeyError as e:
            print(f"koi: {e.args[0]}", file=sys.stderr)
            return 1
        except ValueError as e:
            print(f"koi: {e}; nothing changed", file=sys.stderr)
            return 1
        return 0
    rows = ops.open_human_actions(board)
    if not rows:
        print("no open human actions")
    for t, a in rows:
        print(f"{t.id} {a['id']}{' [blocking]' if a.get('blocking') else ''} {a.get('what', '')}")
        for k in ("why", "how"):
            if a.get(k):
                print(f"    {k}: {a[k]}")
    return 0


def cmd_retry(args) -> int:
    board = Board.for_config(_cfg(args))
    tid = _pick_ticket(args, board, "retry", first=("needs_human",))
    if tid is None:
        return 1
    print(ops.retry(board, tid, args.note, args.to, workflow=_cfg(args).workflow))
    return 0


def cmd_move(args) -> int:
    cfg = _cfg(args)
    board = Board.for_config(cfg)
    if not args.id and not prompt.interactive(args):
        _missing("move", "id, status")
    tid = _pick_ticket(args, board, "move")
    if tid is None:
        return 1
    status = args.status
    if not status:
        if not prompt.interactive(args):
            _missing("move", "status")
        cur = board.get(tid).status
        opts = list(board.statuses)
        status = opts[prompt.choose(f"Move {tid} to which status?", opts,
                                    default=opts.index(cur) if cur in opts else None)]
    if status not in board.statuses:
        titles = {s.id: s.title for s in cfg.workflow.stages}
        legend = "\n".join(f"  {s:<14} {titles.get(s) or CHOICE_HELP['move']['status'].get(s, '')}".rstrip()
                           for s in board.statuses)
        _SUBS["move"].error(f"invalid status: {status!r}\nstatus is one of:\n{legend}")
    print(ops.set_status(board, tid, status, f"moved to {status}"))
    return 0


def cmd_pause(args) -> int:
    store, board = _stores(_cfg(args))
    print(ops.pause(store, board, args.id))
    return 0


def cmd_resume(args) -> int:
    store, board = _stores(_cfg(args))
    print(ops.resume(store, board, args.id, args.force))
    return 0


def cmd_usage(args) -> int:
    from koi import usage

    u = usage.fetch()
    try:
        cfg = _cfg(args)
    except (Exception, SystemExit):  # no project in this folder: show usage without the pace line
        cfg = None
    print(ops.usage_text(u, args.full, cfg))
    return 0 if u else 1


def cmd_cost(args) -> int:
    cfg = _cfg(args)
    store, board = _stores(cfg)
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

    cfg = _cfg(args)
    store, board = _stores(cfg)
    now = dt.datetime.now(dt.timezone.utc)
    print(digest.render(digest.build(cfg, store, board, now=now, usage=_digest_usage())))
    if args.mark:
        store.set("digest_last", now.isoformat())
    return 0


def cmd_issues(args, provider=None) -> int:
    """`koi issues sync`: push every ticket to the issue mirror now and wait."""
    from koi.issues import mirror as mirror_mod, setup
    from koi.store import Store

    cfg = _cfg(args)
    if cfg.issues.mode != "mirror":
        print("koi issues sync: issues.mode is off; set `issues.mode: mirror` first (koi config set issues.mode mirror).",
              file=sys.stderr)
        return 1
    if provider is None:
        provider, _found, problem = setup.resolve(cfg)
        if provider is None:
            print(f"koi issues sync: {problem}", file=sys.stderr)
            return 1
    store = Store(cfg.db_path)
    tickets = _stores(cfg)[1].tickets()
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

    e = _jobs_engine(_cfg(args))
    if args.action == "run":
        if not args.name:
            print("koi jobs run: which job? (see `koi jobs list`)", file=sys.stderr)
            return 2
        try:
            res = routines.run(e, args.name)
            print(res)
            if res.startswith(f"{args.name}: failed"):
                return 1
        except ValueError as ex:
            print(f"koi jobs run: {ex}", file=sys.stderr)
            return 1
        except Exception as ex:  # a failing job
            print(f"koi jobs run: {args.name} failed: {ex}", file=sys.stderr)
            return 1
        return 0
    rows = routines.overview(e)
    if args.action == "show":
        row = next((r for r in rows if r["name"] == args.name), None)
        if row is None:
            print(f"koi jobs show: {'which job?' if not args.name else 'unknown routine ' + repr(args.name)} (see `koi jobs list`)", file=sys.stderr)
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

    cfg = _cfg(args)
    store, _ = _stores(cfg)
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

    cfg = _cfg_ask(args)
    store = Store(cfg.db_path)
    e = Engine(cfg, store=store, notifier=Notifier(store, cfg.telegram.chat_ids, echo=False), bot=False)
    text = e.release_text(args.version, by="cli")
    print(text)
    if not text.startswith("released"):
        return 1
    g = cfg.git
    if g.self_update and g.work_branch != g.release_branch and _pid_alive(cfg):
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

    cfg = _cfg(args)
    store = Store(cfg.db_path)
    e = Engine(cfg, store=store, notifier=Notifier(store, cfg.telegram.chat_ids, echo=False), bot=False)
    if not cfg.brain.enabled:
        print("the brain is disabled (brain.enabled: false)")
        return 1
    res = e.brain_housekeeping(force=True)
    if res is None:
        print("brain maintenance failed; see `koi logs` (brain_error)")
        return 1
    print(f"fixed {len(res['fixed'])}, skeleton areas rewritten {len(res['skeleton'])}, "
          f"needs attention {len(res['attention'])}")
    for ln in res["attention"]:
        print(f"  - {ln}")
    return 0


def cmd_logs(args) -> int:
    from koi.store import Store

    cfg = _cfg(args)
    store = Store(cfg.db_path)
    target = args.target
    if not target:
        if not prompt.interactive(args):
            _missing("logs", "target")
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


def cmd_smoke(args) -> int:
    import json

    print(json.dumps({"projects": ops.smoke_probe()}))
    return 0


def cmd_doctor(args) -> int:
    from koi import doctor, migrate

    try:
        cfg = _cfg(args)
    except SystemExit:
        if not migrate.detect():
            raise
        # old layout, nothing migrated yet: no project config to check, only report the leftovers
        lines = ["koi doctor · old layout"] + [c.line() for c in doctor.check_layout(None)]
        print("\n".join(lines))
        return 0
    text, code = doctor.doctor(cfg)
    print(text)
    return code


def cmd_ci_check(args) -> int:
    from koi import ci_parity

    argv = ["--ref", args.ref, "--repo", args.repo]
    for p in args.python or []:
        argv += ["--python", p]
    return ci_parity.main(argv)


def cmd_image(args) -> int:
    from koi.runners.docker import build_image, parse_tools

    try:
        tools = parse_tools(getattr(args, "tools", None))
    except ValueError as e:
        raise SystemExit(f"koi: --tools: {e}")
    cfg = _cfg(args) if config_mod.projects() else None
    kw = {"tools": tools} if tools else {}
    return build_image(args.tag or (cfg.runner.image if cfg else "koi-agent:latest"),
                       browser=not getattr(args, "no_browser", False), **kw)


def cmd_update(args) -> int:
    from koi import lifecycle

    return lifecycle.update(version=args.version)


def cmd_uninstall(args) -> int:
    from koi import lifecycle

    home = paths.home()
    install = lifecycle.read_install()
    found = lifecycle.discover()
    if install is None:
        print("koi was not installed by install.sh: the koi package itself is left alone "
              f"(remove it yourself, e.g. `pip uninstall {lifecycle.PACKAGE_NAME}`).")
    delete_home = False
    if home.exists():
        if args.purge:
            delete_home = True
            print(f"--purge: {home} will be deleted. Lost for good:")
            for line in lifecycle.what_is_lost(home):
                print(f"  - {line}")
        elif not args.dry_run and prompt.interactive(args):
            delete_home = prompt.confirm(f"Delete {home}? tickets, history and tokens in config/*.env will be lost", False)
    steps = lifecycle.plan_uninstall(install, home, delete_home=delete_home, pid=_pid_alive(), **found)
    if args.dry_run:
        print("koi uninstall would:")
        for i, step in enumerate(steps, 1):
            print(f"  {i}. {step.description}")
        return 0
    failed = 0
    for step in steps:
        print(f"- {step.description}")
        try:
            step.action()
        except Exception as e:  # keep going: a half-done uninstall is worse than a reported failure
            failed += 1
            print(f"  failed: {e}", file=sys.stderr)
    print("koi is uninstalled." if not failed else f"koi uninstall finished with {failed} failed step(s).")
    return 1 if failed else 0


# ------------------------------------------------------------------ koi config
CONFIG_FILES = {
    "project": "config/projects/<n>.yaml (default)",
    "global": "config/koi.yaml",
    "secrets": "config/secrets.env",
    "project-secrets": "config/projects/<n>.env",
}
_FILE_SCOPE = {"project": "project", "global": "global", "secrets": "secret_shared",
               "project-secrets": "secret_project"}


def _project_name(args) -> str:
    """The project for project settings, without loading its config (so a broken file can still be fixed)."""
    cached = getattr(args, "_config_project", None)
    if cached:
        return cached
    name = getattr(args, "project", None) or os.environ.get("KOI_PROJECT")
    if name:
        if not config_mod.exists(name):
            raise SystemExit(f"koi: no project named {name!r} (run `koi init`)")
    else:
        name = config_mod.find_project(None).name
    args._config_project = name
    return name


def _setting_scope(args, s) -> tuple[str, str | None]:
    """Where a setting is read and written. Secrets go to the shared file unless -p/--project NAME (or
    project-only). `--global` writes the machine-wide level: koi.yaml (`defaults:` for project keys) or secrets.env."""
    from koi import settings

    glob = getattr(args, "glob", False)
    if glob and getattr(args, "project", None):
        raise ValueError("--global and --project cannot be used together")
    if s.scope == "global":
        return "global", None
    if s.secret:
        if glob:
            if s.scope == "secret_project":
                raise ValueError(f"{s.key} is set per project only (use --project NAME)")
            return "secret_shared", None
        if s.scope == "secret_project" or getattr(args, "project", None):
            return "secret_project", _project_name(args)
        return "secret_shared", None
    if glob:
        if not settings.machine_wide_ok(s):
            raise ValueError(f"{s.key} cannot be set machine-wide (per project only); use --project NAME")
        return "global_default", None
    return "project", _project_name(args)


def _changed(path, s=None, scope: str = "project") -> None:
    """`s`: the Setting changed (None: a whole file, e.g. `koi config edit` of `scope`)."""
    if path is None:
        print("unchanged (already that value)")
        return
    print(f"saved {path} (backup in {paths.config_backups_dir()})")
    if _pid_alive():
        if s is not None and not s.restart:
            print("koi is running: applies live (picked up within a tick)")
        elif s is None and scope == "project":
            print("koi is running: project settings apply live; changes to repo, secrets or runner.kind "
                  "need a restart (`koi down`, then `koi up`)")
        else:
            print("koi is running: restart koi to apply (`koi down`, then `koi up`)")
    else:
        print("applies the next time koi starts")


def _secret_input(args, s) -> str | None:
    import getpass

    if args.stdin:
        return sys.stdin.read().rstrip("\r\n")
    if prompt.interactive(args):
        try:
            return getpass.getpass(f"{s.key} (hidden): ")
        except (EOFError, KeyboardInterrupt):
            prompt._cancel()
    return None


def _config_rows(args, group: str | None):
    """(rows, skipped, with_origin). Origin (project / machine-wide / built-in default) is shown once a project is known."""
    from koi import settings

    try:
        project = _project_name(args)
    except SystemExit:
        project = None
    rows, skipped = [], False
    for s in settings.all_settings(group):
        if project is None and s.scope not in ("global", "secret_shared"):
            skipped = True
            continue
        info = settings.resolve(project, s.key)
        if s.secret:
            value, default = ("set" if info["set"] else "not set"), "-"
        else:
            value = settings.show(info["value"])
            default = "(required)" if s.key == "project.repo" else settings.show(s.default)
        rows.append((s.key, value, default, "restart" if s.restart else "live", info["origin"]))
    return rows, skipped, project is not None


def _config_list(args) -> int:
    from koi import settings

    if args.group and args.group not in settings.GROUPS:
        print(f"koi: unknown group {args.group!r} (one of {', '.join(settings.GROUPS)})", file=sys.stderr)
        return 2
    rows, skipped, _ = _config_rows(args, args.group)
    head = ("KEY", "VALUE", "DEFAULT", "APPLIES", "ORIGIN")
    n = 5
    rows = [head, *rows]
    widths = [max(len(r[i]) for r in rows) for i in range(n - 1)]
    for r in rows:
        print("  ".join(f"{c:<{widths[i]}}" if i < n - 1 else c for i, c in enumerate(r)))
    if skipped:
        print("(project settings not shown: pass -p NAME or run inside a project's repo)")
    return 0


def _config_edit(args) -> int:
    import shlex
    import shutil
    import tempfile

    from koi import settings

    which = args.key or "project"
    if which not in _FILE_SCOPE:
        print(f"koi: edit one of: {', '.join(CONFIG_FILES)}", file=sys.stderr)
        return 2
    scope = _FILE_SCOPE[which]
    name = _project_name(args) if scope in ("project", "secret_project") else None
    path = settings.file_for(scope, name)
    original = path.read_text() if path.exists() else ""
    editor = shlex.split(os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi")
    tmpdir = tempfile.mkdtemp(prefix="koi-edit-")  # mode 700: the copy of a .env file stays private
    tmp = Path(tmpdir) / path.name
    try:
        paths.ensure_secret_file(tmp, original)
        while True:
            rc = subprocess.call([*editor, str(tmp)])
            text = tmp.read_text()
            if rc != 0:
                print(f"koi: the editor exited with {rc}; nothing was changed", file=sys.stderr)
                return 1
            if text == original:
                print("no changes")
                return 0
            try:
                settings.check_text(scope, name, text)
                break
            except ValueError as e:
                print(f"koi: {e}", file=sys.stderr)
                if prompt.interactive(args) and prompt.confirm("Edit again?", True):
                    continue
                print("nothing was changed", file=sys.stderr)
                return 1
        _changed(settings.write_file(scope, name, text), None, scope)
        return 0
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def _config_menu(args) -> int:
    import getpass

    from koi import settings

    try:
        project = _project_name(args)
    except SystemExit:
        project = None
    while True:
        groups = list(settings.GROUPS)
        g = groups[prompt.choose("Which group?", [f"{k}: {v}" for k, v in settings.GROUPS.items()])]
        items = [s for s in settings.all_settings(g) if project or s.scope in ("global", "secret_shared")]
        if not items:
            print("these are project settings: pass -p NAME or run inside a project's repo")
            return 1
        infos = [settings.get(*_setting_scope(args, s), s.key) for s in items]
        labels = [f"{s.key} = {('set' if i['set'] else 'not set') if s.secret else settings.show(i['value'])}"
                  for s, i in zip(items, infos)]
        k = prompt.choose("Which setting?", labels)
        s, info = items[k], infos[k]
        scope, name = _setting_scope(args, s)
        print(f"\n{s.key}: {s.help}")
        if s.secret:
            print(f"  currently {'set' if info['set'] else 'not set'} in {settings.file_for(scope, name)}")
        else:
            print(f"  current: {settings.show(info['value'])}   default: {settings.show(s.default)}")
            allowed = settings._allowed(s).replace(" \\|", ",")
            if allowed:
                print(f"  allowed: {allowed}")
        action = prompt.choose("What now?", ["set a new value", "reset to the default", "cancel"])
        try:
            if action == 0:
                if s.secret:
                    try:
                        value = getpass.getpass("New value (hidden, empty = cancel): ")
                    except (EOFError, KeyboardInterrupt):
                        prompt._cancel()
                    if value:
                        _changed(settings.set_value(scope, name, s.key, value), s)
                else:
                    current = "" if info["value"] is None else settings.show(info["value"])
                    text = prompt.ask("New value", current)
                    if text != current:
                        _changed(settings.set_value(scope, name, s.key, text), s)
            elif action == 1:
                _changed(settings.reset_to_default(scope, name, s.key), s)
        except ValueError as e:
            print(f"koi: {e}", file=sys.stderr)
        if not prompt.confirm("Change another setting?", False):
            return 0


def _role_file(args) -> tuple[str, Path]:
    """The checked role name and its file in this project's roles directory (a bad name is a usage error)."""
    from koi import prompts

    name = _project_name(args)
    if not args.name:
        _missing("role", "NAME")
    try:
        role = prompts.check_role_name(args.name)
    except ValueError as e:
        raise SystemExit(f"koi: {e}")
    return role, paths.project_roles_dir(name) / f"{role}.md"


def cmd_role(args) -> int:
    import difflib
    import shlex

    from koi import prompts

    if args.action == "list":
        rows = prompts.list_roles(paths.project_roles_dir(_project_name(args)))
        width = max(len(n) for n, _ in rows)
        print(f"{'ROLE':<{width}}  SOURCE")
        for name, kind in rows:
            print(f"{name:<{width}}  {kind}")
        return 0

    role, path = _role_file(args)
    builtin = prompts.builtin_text(role)
    if args.action == "edit":
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(builtin or "")
            print(f"{'copied the built-in' if builtin is not None else 'new custom role'} {role} to {path}")
        editor = shlex.split(os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi")
        rc = subprocess.call([*editor, str(path)])
        if rc != 0:
            print(f"koi: the editor exited with {rc}", file=sys.stderr)
            return rc
        if not path.read_text().strip():
            print(f"koi: {role} is empty: agents of this role get no instructions (edit it again or `koi role reset {role}`)",
                  file=sys.stderr)
        return 0
    if not path.exists():
        if builtin is None:
            print(f"koi: no role {role!r} in this project (see `koi role list`)", file=sys.stderr)
            return 1
        print(f"{role} uses the built-in prompt (no override)")
        return 0
    if args.action == "reset":
        if builtin is None and not args.yes:
            print(f"koi: {role} is a custom role with no built-in: resetting deletes it; add --yes to do it",
                  file=sys.stderr)
            return 1
        path.unlink()
        print(f"reset {role}: {path} deleted, " + ("the built-in is used again" if builtin is not None else "the role is gone"))
        return 0
    # diff: the built-in (or nothing, for a custom role) against the project's file
    before = (builtin or "").splitlines(keepends=True)
    after = path.read_text().splitlines(keepends=True)
    text = "".join(difflib.unified_diff(before, after, fromfile=f"built-in/{role}.md", tofile=str(path)))
    print(text or f"{role}: the override is the same as the built-in")
    return 0


def cmd_config(args) -> int:
    from koi import settings

    action = args.action
    if action is None:
        if prompt.interactive(args):
            return _config_menu(args)
        _missing("config", "action")
    try:
        if action == "path":
            if args.key:
                s = settings.find(args.key)
                print(settings.file_for(*_setting_scope(args, s)))
                return 0
            print(f"global:          {paths.global_config()}")
            print(f"secrets:         {paths.secrets_env()}")
            try:
                name = _project_name(args)
                print(f"project:         {paths.project_config(name)}")
                print(f"project secrets: {paths.project_env(name)}")
            except SystemExit:
                pass
            print(f"backups:         {paths.config_backups_dir()}")
            return 0
        if action == "list":
            return _config_list(args)
        if action == "edit":
            return _config_edit(args)
        if not args.key:
            _missing("config", "KEY")
        s = settings.find(args.key)
        scope, name = _setting_scope(args, s)
        if action == "get":
            if scope in ("global_default", "secret_shared") and getattr(args, "glob", False):
                info = settings.get(scope, name, s.key)  # --global: just the machine-wide level
                origin = "machine-wide" if info["set"] else ("not set" if s.secret else "built-in default")
            elif s.secret and not args.show_origin:
                info = settings.get(scope, name, s.key)  # the level this flag selects (as before)
                origin = ""
            else:
                info = settings.resolve(name if scope in ("project", "secret_project") else None, s.key)
                origin = info["origin"]
            text = ("set" if info["set"] else "not set") if s.secret else settings.show(info["value"])
            print(f"{text}\t{origin}" if args.show_origin else text)
            return 0
        if action == "unset":
            _changed(settings.reset_to_default(scope, name, s.key), s)
            return 0
        # set
        value = args.value
        if s.secret:
            if value is not None:
                print("koi: warning: a secret on the command line can end up in your shell history; "
                      "use --stdin or leave the value out to be asked", file=sys.stderr)
            else:
                value = _secret_input(args, s)
        elif value is None and args.stdin:
            value = sys.stdin.read().strip()
        elif value is None and prompt.interactive(args):
            value = prompt.ask(f"{s.key}", settings.show(settings.get(scope, name, s.key)["value"]))
        if value is None:
            _missing("config", "VALUE")
        _changed(settings.set_value(scope, name, s.key, value), s)
        return 0
    except ValueError as e:
        print(f"koi: {e}", file=sys.stderr)
        return 1


def _workflow_problems(raw) -> tuple[w.Workflow | None, list[str]]:
    """(workflow, errors) for a project file's `workflow:` value (None = absent = standard)."""
    try:
        wf = w.parse_workflow(raw)
    except ValueError as e:
        return None, [str(e)]
    return wf, w.validate(wf)


def _workflow_table(wf: w.Workflow) -> str:
    rows = [("STAGE", "LABEL", "TITLE", "KIND", "ROLES", "ON PASS", "ON FAIL", "MODEL", "TOOL")]
    for s in wf.stages:
        rows.append((s.id, w.lane_label(s.id, wf), s.title, s.kind, ",".join(s.roles) or "-", s.on_pass, s.on_fail, s.model,
                     s.tool or "-"))
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    return "\n".join("  ".join(c.ljust(widths[i]) for i, c in enumerate(r)).rstrip() for r in rows)


def cmd_workflow_show(args) -> int:
    from koi import settings

    name = _project_name(args)
    present, raw = settings.read_path("project", name, ["workflow"])
    if not present or raw is None:
        source = "the default (standard; the file has no workflow: key)"
    elif isinstance(raw, str):
        source = f"the preset {raw}"
    else:
        source = "a list of stages in the project file"
    wf, errors = _workflow_problems(raw if present else None)
    print(f"project {name}: workflow is {source}")
    if wf is not None:
        print(_workflow_table(wf))
    if errors:
        print("validation: invalid", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        return 1
    print("validation: ok")
    return 0


def _workflow_removal(args, name: str, old_raw, wf_new: w.Workflow) -> tuple[list[str], list]:
    """(removed stage ids, tickets to move); a refusal (nothing changed) exits with the message of ops.workflow_removal."""
    old_wf, errors = _workflow_problems(old_raw)
    if old_wf is None or errors:
        raise SystemExit("koi: the current workflow is invalid, so removed stages cannot be checked: "
                         "fix it first (`koi workflow show`, `koi config edit`)")
    try:
        return ops.workflow_removal(name, old_wf, wf_new, args.move_to, "--move-to STAGE")
    except ValueError as e:
        raise SystemExit(f"koi: {e}")


def _workflow_apply(args, name: str, raw_new, wf_new: w.Workflow) -> int:
    """Write a new `workflow:` value. Order: check the text (the whole project file must load), check removed
    stages, move the tickets (one log line each), write the file. A failed check writes nothing."""
    from koi import settings

    present, old_raw = settings.read_path("project", name, ["workflow"])
    text = settings.block_text("project", name, "workflow", raw_new)
    target = settings.file_for("project", name)
    if text == (target.read_text() if target.exists() else ""):
        print("unchanged (already that workflow)")
        return 0
    settings.check_text("project", name, text)
    removed, moving = _workflow_removal(args, name, old_raw if present else None, wf_new)
    for tid in ops.workflow_move(name, wf_new, removed, moving, args.move_to):
        print(f"moved {tid} to {args.move_to}")
    _changed(settings.write_file("project", name, text), None, "project")
    return 0


def cmd_workflow_preset(args) -> int:
    if args.arg not in w.PRESETS:
        _missing("workflow", f"NAME (one of {', '.join(w.PRESETS)})")
    return _workflow_apply(args, _project_name(args), args.arg, w.preset(args.arg))


def cmd_workflow_stage_tool(args) -> int:
    """`koi workflow edit --stage ID --tool NAME`: set one stage's `tool:` without an editor. A preset is written
    out as its list of stages first. `--tool default` removes the key (the stage uses the project's `tool`)."""
    from koi import executors, mcp_cli

    name = _project_name(args)
    try:
        wf, raw = mcp_cli._workflow(name)
    except ValueError as e:
        raise SystemExit(f"koi: the current workflow is invalid: {e}")
    stages = mcp_cli._materialize(wf, raw)
    st = next((d for d in stages if isinstance(d, dict) and d.get("id") == args.stage), None)
    if st is None:
        raise SystemExit(f"koi: no stage {args.stage!r} (stages: {', '.join(wf.ids)})")
    tool = args.tool.strip()
    if tool == "default":
        st.pop("tool", None)
    elif tool not in executors.names() or tool == "human":
        raise SystemExit(f"koi: unknown tool {tool!r} (use {', '.join(n for n in executors.names() if n != 'human')}, or default)")
    else:
        st["tool"] = tool
    try:
        wf_new, errors = _workflow_problems(stages)
    except ValueError as e:
        raise SystemExit(f"koi: {e}")
    if errors:
        raise SystemExit("koi: invalid workflow: " + "; ".join(errors))
    try:
        return _workflow_apply(args, name, stages, wf_new)
    except ValueError as e:
        print(f"koi: {e}", file=sys.stderr)
        return 1


def cmd_workflow_edit(args) -> int:
    import shlex
    import shutil
    import tempfile

    import yaml

    from koi import settings

    name = _project_name(args)
    present, raw = settings.read_path("project", name, ["workflow"])
    if not present or raw is None:
        raw = "standard"
    body = raw + "\n" if isinstance(raw, str) else yaml.safe_dump(raw, default_flow_style=False,
                                                                 sort_keys=False, allow_unicode=True)
    header = ("# koi workflow: a preset name (standard, solo, strict, docs-only) or a list of stages.\n"
              "# Saved only when it is valid. Tickets in a stage you remove need --move-to STAGE.\n")
    original = header + body
    editor = shlex.split(os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi")
    tmpdir = tempfile.mkdtemp(prefix="koi-workflow-")  # the editor gets a private copy, removed afterwards
    tmp = Path(tmpdir) / f"{name}-workflow.yaml"
    try:
        tmp.write_text(original)
        while True:
            rc = subprocess.call([*editor, str(tmp)])
            text = tmp.read_text()
            if rc != 0:
                print(f"koi: the editor exited with {rc}; nothing was changed", file=sys.stderr)
                return 1
            if text == original:
                print("no changes")
                return 0
            try:
                value = yaml.safe_load(text)
                if value is None:
                    raise ValueError("the workflow is empty: write a preset name or a list of stages")
                wf, errors = _workflow_problems(value)
                if errors:
                    raise ValueError("invalid workflow: " + "; ".join(errors))
                return _workflow_apply(args, name, value, wf)
            except yaml.YAMLError as e:
                problem = f"not valid YAML: {e}"
            except ValueError as e:
                problem = str(e)
            print(f"koi: {problem}", file=sys.stderr)
            if not (prompt.interactive(args) and prompt.confirm("Edit again?", True)):
                print("nothing was changed", file=sys.stderr)
                return 1
    except ValueError as e:  # the project file itself (read or write)
        print(f"koi: {e}", file=sys.stderr)
        return 1
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def cmd_mcp(args) -> int:
    from koi import mcp_cli

    return mcp_cli.run(args)


def cmd_skills(args) -> int:
    from koi import skills_cli

    return skills_cli.run(args)


def cmd_workflow(args) -> int:
    if args.action is None:
        _missing("workflow", "action")
    if args.action == "preset":
        if not args.arg:
            _missing("workflow", f"NAME (one of {', '.join(w.PRESETS)})")
        return cmd_workflow_preset(args)
    if args.arg:
        _SUBS["workflow"].error(f"{args.action} takes no NAME")
    if getattr(args, "stage", None) or getattr(args, "tool", None):
        if args.action != "edit" or not (args.stage and args.tool):
            _SUBS["workflow"].error("--stage and --tool go together, with edit: koi workflow edit --stage ID --tool NAME")
        return cmd_workflow_stage_tool(args)
    if args.action == "show":
        return cmd_workflow_show(args)
    return cmd_workflow_edit(args)


# What each choice of a positional argument means, shown after a usage error. Keyed by command, then
# argument dest, then choice. tests/test_cli_errors.py fails when a choice here is missing.
CHOICE_HELP: dict[str, dict[str, dict[str, str]]] = {
    "brain": {"action": {"maintain": "fix map notes, refresh code outlines, list what needs attention (no AI)"}},
    "issues": {"action": {"sync": "create or update one issue per ticket now, ignoring debounce and backoff"}},
    "jobs": {"action": {"list": "show idle jobs with last and next run",
                        "show": "one routine's details and history: koi jobs show NAME",
                        "run": "run one now, ignoring its schedule: koi jobs run NAME"}},
    "actions": {"action": {"list": "show open human actions (default)",
                           "resolve": "mark one done: koi actions resolve T-012 A1",
                           "apply": "write the action's setting, then resolve: koi actions apply T-012 A1"}},
    "service": {"action": {
        "install": "start koi at login (systemd user unit) and start it now",
        "uninstall": "stop and remove the login service",
        "status": "show whether the service is installed and running",
    }},
    "project": {"action": {
        "list": "list the projects koi knows",
        "new": 'create a project from an idea: `koi project new NAME --idea "..."`',
        "add": "add an existing git repository: `koi project add PATH`",
    }},
    "config": {"action": {
        "get": "print a setting (secrets: only `set` or `not set`)",
        "set": "change a setting: `koi config set KEY VALUE` (secrets: --stdin or asked, hidden)",
        "unset": "reset a setting to its default (removes it from the file)",
        "list": "every setting with its value and default (`--group G`)",
        "edit": "open a config file in $VISUAL/$EDITOR, validated before it is saved",
        "path": "where the config files are (or the file of one KEY)",
    }},
    "image": {"action": {"build": "build the agent image (`--tag NAME` picks its name, `--no-browser` skips Chromium and koi-shot, `--tools claude,codex` picks the agent CLIs)"}},
    "role": {"action": {
        "list": "every role with its source: built-in, override (a project copy of a built-in), or custom",
        "edit": "copy the built-in to the project (if not yet) and open it in $VISUAL/$EDITOR; a new name makes a custom role",
        "reset": "delete the project's file so the built-in is used again (a custom role needs --yes)",
        "diff": "show how the project's file differs from the built-in",
    }},
    "mcp": {"action": {
        "list": "show the servers, where each is defined, and whether its secrets are set",
        "add": "define a server: koi mcp add NAME --command CMD [--arg A] | --url URL [--secret-env VAR]",
        "edit": "change a server defined at this level: koi mcp edit NAME --url URL ...",
        "remove": "delete a server (refused while a stage uses it)",
        "enable": "let stages use the server again",
        "disable": "keep the definition but leave the server out of every run",
        "import": "copy servers you pick from .mcp.json, ~/.claude.json, ~/.claude/settings.json or ~/.codex/config.toml (added disabled and unassigned)",
        "assign": "set a stage's servers: koi mcp assign STAGE [SERVER ...] -p NAME (none clears it; comments inside the workflow block are lost)",
    }},
    "skills": {"action": {
        "list": "every skill with its source, the roles that get it, its token cost and folder size (`--json`; `-p NAME` shows a project's roles)",
        "add": "copy a local folder with SKILL.md into your skills folder: koi skills add PATH (`--force` replaces one of the same name)",
        "remove": "delete one of your own skills: koi skills remove NAME (refused while a role or stage still uses it)",
        "assign": "set the skills a role gets: koi skills assign ROLE NAME... [-p NAME] (`--clear` removes the role's list)",
    }},
    "workflow": {
        "action": {
            "show": "print the project's stages and whether the workflow is valid",
            "edit": "open the workflow in $VISUAL/$EDITOR; saved only when valid (`--move-to STAGE` for removed stages)",
            "preset": "switch to a preset: `koi workflow preset NAME` (`--move-to STAGE` for removed stages)",
        },
        "arg": {
            "standard": "today's pipeline (the default)",
            "solo": "plan, then build: no review or test stages",
            "strict": "standard plus a security review after review",
            "docs-only": "plan, write, review: no test stage",
        },
    },
    "move": {"status": {
        "backlog": "needs a plan (the planner picks it up)",
        "planned": "plan ready, waiting for a programmer",
        "in_progress": "a programmer or uiux is working, or rework after review or tests",
        "review": "waiting for the reviewer",
        "testing": "waiting for the tester",
        "ready_to_merge": "reviewed and tested; you merge the branch",
        "split": "split into children; becomes done when they all are (set by koi)",
        "done": "finished",
        "needs_human": "an agent needs your answer (`koi show T-3`, then `koi retry T-3`)",
        "paused": "set aside until `koi resume T-3` puts it back",
    }},
    "cost": {"period": {
        "today": "since midnight (UTC)",
        "week": "the last 7 days",
        "month": "since the 1st of this month (default)",
    }},
}


class _AnyStatus(tuple):
    """`koi move` choices: the default statuses are listed in help, but a project's workflow may add stage ids,
    so argparse accepts any value and `cmd_move` checks it against the project's board."""

    def __contains__(self, item) -> bool:
        return True


class _KoiParser(argparse.ArgumentParser):
    """argparse whose usage errors also say what can be done: the commands, or the choices of an argument."""

    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        self.exit(2, f"{self.prog}: error: {message}\n{self._what_to_do()}")

    def _what_to_do(self) -> str:
        subs = next((a for a in self._actions if isinstance(a, argparse._SubParsersAction)), None)
        if subs is not None:  # the top-level parser: list the commands
            # commands added without help= (e.g. `smoke`) are internal and not listed
            helps = {a.dest: a.help or "" for a in subs._choices_actions}
            width = max((len(name) for name in helps), default=0)
            lines = ["commands:"]
            lines += [f"  {name:<{width}}  {helps[name]}".rstrip() for name in subs.choices if name in helps]
            lines.append("run `koi <command> -h` for details")
            return "\n".join(lines) + "\n"
        cmd = self.prog.split()[-1]
        lines = []
        for a in self._actions:
            if a.option_strings or not a.choices or isinstance(a, argparse._SubParsersAction):
                continue
            explained = CHOICE_HELP.get(cmd, {}).get(a.dest, {})
            width = max(len(str(c)) for c in a.choices)
            lines.append(f"{a.dest} is one of:")
            lines += [f"  {c:<{width}}  {explained.get(c, '')}".rstrip() for c in a.choices]
        lines.append(f"More: koi {cmd} -h")
        return "\n".join(lines) + "\n"


def _hint_for(msg: str) -> str:
    """A next step for a runtime error we know about (empty when we don't)."""
    if msg.startswith("no ticket "):
        return "Try `koi status -a` to list the ticket ids."
    return ""


def _build_parser() -> argparse.ArgumentParser:
    p = _KoiParser(prog="koi", description="A self-hosted software team of Claude Code agents.")
    p.add_argument("-p", "--project", help="project name (default: the one whose repo you are in)")
    p.add_argument("--no-input", action="store_true",
                   help="never ask questions, even in a terminal: a missing argument is an error")
    p.add_argument("--version", action="version", version=f"koi {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)
    _SUBS.clear()

    s = sub.add_parser("init", help="set up koi for a git repository")
    s.add_argument("repo", nargs="?")
    s.add_argument("--name")
    s.add_argument("--billing", choices=["subscription", "api"], default="subscription")
    s.add_argument("--runner", choices=["docker", "local"], help="default: docker if it is running, else local")
    s.add_argument("--auto-merge", action="store_true", help="koi merges by itself after review and tests")
    s.add_argument("--verify", help='command run on the merged code before pushing, e.g. "python3 -m pytest -q"')
    s.add_argument("--branch", help="release branch name (default: detected main/master/current)")
    s.add_argument("-y", "--yes", action="store_true", help="don't ask: accept the detected defaults")
    s.set_defaults(fn=cmd_init)

    s = sub.add_parser("up", help="start koi for every project (or only -p NAME), plus the dashboard")
    s.add_argument("-d", "--detach", action="store_true", help="run in the background")
    s.add_argument("--once", action="store_true", help="run a single tick (debugging)")
    s.set_defaults(fn=cmd_up)

    s = sub.add_parser("service", help="start koi at login (Linux systemd user service)")
    s.add_argument("action", choices=["install", "uninstall", "status"])
    s.add_argument("--no-start", action="store_true", help="install: enable for next login, don't start now")
    s.set_defaults(fn=cmd_service)

    sub.add_parser("down", help="stop koi and its runs (work is kept)").set_defaults(fn=cmd_down)

    s = sub.add_parser("dash", help="start the web dashboard in Docker (http://localhost:7777)",
                       description="Start the dashboard. --lan also serves it on this machine's private network "
                       "(plain HTTP, device pairing needed) and prints a pairing code; --no-lan turns that off.",
                       epilog="phone use: `koi dash --lan`, `koi dash pair` (new code), `koi dash devices`, "
                       "`koi dash revoke ID|--all`")
    s.add_argument("--lan", action="store_true", help="also serve on the local network (sets dashboard_lan on) and pair a phone")
    s.add_argument("--no-lan", action="store_true", help="serve on this computer only (sets dashboard_lan off)")
    s.add_argument("--local", action="store_true", help="run it here, without Docker")
    s.add_argument("--stop", action="store_true", help="stop the dashboard container")
    s.add_argument("--serve", action="store_true", help=argparse.SUPPRESS)
    s.add_argument("--host", default="127.0.0.1", help=argparse.SUPPRESS)
    s.add_argument("--port", type=int, default=0)
    s.set_defaults(fn=cmd_dash)
    ds = s.add_subparsers(dest="dash_cmd")
    ds.add_parser("pair", help="print a one-time pairing code and the pairing URL")
    ds.add_parser("devices", help="list paired devices")
    r = ds.add_parser("revoke", help="sign a paired device out")
    r.add_argument("id", nargs="?", help="device ID from `koi dash devices`")
    r.add_argument("--all", action="store_true", help="revoke every device")

    s = sub.add_parser("project", help="list projects, create a new one from an idea, or add a repository",
                       epilog="`new` and `add` without a name/path: " + HINT)
    s.add_argument("action", choices=["list", "new", "add"])
    s.add_argument("target", nargs="?", help="new: project name · add: path to a git repository")
    s.add_argument("--idea", help="new: the first idea for the planner")
    s.add_argument("--name", help="add: project name (default: the folder name)")
    s.add_argument("--auto-merge", action="store_true", help="add: koi merges by itself")
    s.add_argument("--no-auto-merge", action="store_true", help="new: you merge instead of koi")
    s.add_argument("--verify", help="add: test command run on merged code before pushing")
    s.add_argument("--runner", choices=["docker", "local"], help="add: default docker if it is running, else local")
    s.add_argument("--branch", help="add: release branch name (default: detected)")
    s.add_argument("-y", "--yes", action="store_true", help="add: don't ask, accept the detected defaults")
    s.set_defaults(fn=cmd_project)

    from koi import settings as settings_mod

    s = sub.add_parser(
        "config", help="show and change settings (interactive menu without arguments)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=textwrap.fill("Read and change koi's settings. Keys without a dot live in config/koi.yaml (all projects), "
                    "dotted keys in config/projects/<n>.yaml (-p NAME), UPPER_CASE secrets in config/secrets.env "
                    "(with -p NAME: config/projects/<n>.env). Changes keep comments, are validated, backed up to "
                    "state/config-backups/ and apply the next time koi starts. Avoid secrets on the command "
                    "line: use --stdin or let koi ask (hidden). A project setting resolves project > machine-wide "
                    "(`defaults:` in koi.yaml, `set --global`) > built-in default; `get --show-origin` and `list` show which. "
                    "Without a flag, set/unset act on the project of the current repo (or -p/--project NAME, KOI_PROJECT).", 100),
        epilog="edit FILE is one of:\n" + "".join(f"  {k:<16} {v}\n" for k, v in CONFIG_FILES.items()) + "\n"
               + settings_mod.epilog())
    s.add_argument("action", nargs="?", choices=["get", "set", "unset", "list", "edit", "path"])
    s.add_argument("key", nargs="?", metavar="KEY", help="setting key (edit: which FILE)")
    s.add_argument("value", nargs="?", metavar="VALUE", help="set: the new value")
    s.add_argument("--stdin", action="store_true", help="set: read the value from stdin (for secrets)")
    s.add_argument("--group", help="list: only this group")
    s.add_argument("--show-origin", action="store_true",
                   help="get: print `value<TAB>origin` (project, machine-wide or built-in default; secrets: never the value)")
    s.add_argument("--global", dest="glob", action="store_true",
                   help="get/set/unset: the machine-wide level (koi.yaml `defaults:` for project keys, secrets.env for secrets)")
    s.add_argument("--project", dest="project", metavar="NAME", default=argparse.SUPPRESS,
                   help="get/set/unset: this project's level (same as -p NAME)")
    s.set_defaults(fn=cmd_config)

    s = sub.add_parser("status", help="tickets, runs and recent events")
    s.add_argument("-a", "--all", action="store_true", help="include done tickets")
    s.set_defaults(fn=cmd_status)

    for name in ("idea", "goal"):
        s = sub.add_parser(name, help="give the team an idea; the planner takes it from there", epilog=HINT)
        s.add_argument("text", nargs="*", help="the idea (asked for when missing, in a terminal)")
        s.add_argument("--details")
        s.add_argument("--priority", type=int, default=3)
        s.add_argument("--bug", action="store_true", help="a bug or hotfix (kind: bug) instead of a feature")
        s.set_defaults(fn=cmd_goal)

    s = sub.add_parser("new", help="add a ticket")
    s.add_argument("title", nargs="+")
    s.add_argument("--body-file")
    s.add_argument("--status", choices=["backlog", "planned"], default="backlog")
    s.add_argument("--role", default="auto")
    s.add_argument("--priority", type=int, default=3)
    s.add_argument("--hotfix", action="store_true",
                   help="hotfix lane: branch from the release branch, merge there and release a patch")
    s.add_argument("--depends", help="comma-separated ticket ids")
    s.set_defaults(fn=cmd_new)

    s = sub.add_parser("show", help="show a ticket, its latest handoff and runs", epilog=HINT)
    s.add_argument("id", nargs="?")
    s.set_defaults(fn=cmd_show)

    s = sub.add_parser("why", help="why koi did what it did with a ticket (latest decisions in plain words)", epilog=HINT)
    s.add_argument("id", nargs="?")
    s.add_argument("--limit", type=int, default=10, help="how many decisions (default 10)")
    s.set_defaults(fn=cmd_why)

    s = sub.add_parser("queue", help="the queue: what runs now, what is next and what waits, with the reason", epilog=HINT)
    s.add_argument("--json", action="store_true", help="print the saved queue snapshot as JSON")
    s.set_defaults(fn=cmd_queue)

    s = sub.add_parser("actions", help="list or resolve what agents asked you to do (human_actions)")
    s.add_argument("action", choices=["list", "resolve", "apply"], nargs="?", default="list")
    s.add_argument("id", nargs="?", help="ticket id (resolve, apply)")
    s.add_argument("action_id", nargs="?", help="action id such as A1 (resolve, apply)")
    s.add_argument("--yes", "-y", action="store_true", help="apply without asking")
    s.set_defaults(fn=cmd_actions)

    s = sub.add_parser("retry", help="send a ticket back to work (after needs_human)", epilog=HINT)
    s.add_argument("id", nargs="?", help="ticket (a list to pick from is shown when missing)")
    s.add_argument("--to", choices=["backlog", "planned", "in_progress", "review", "testing"])
    s.add_argument("--note", help="add a note for the agents")
    s.set_defaults(fn=cmd_retry)

    s = sub.add_parser("done", help="mark a ticket done", epilog=HINT)
    s.add_argument("id", nargs="?")
    s.set_defaults(fn=lambda a: cmd_set_status(a, "done", "marked done"))

    s = sub.add_parser("move", help="set a ticket's status", epilog=HINT)
    s.add_argument("id", nargs="?")
    s.add_argument("status", nargs="?", choices=_AnyStatus(STATUSES))
    s.set_defaults(fn=cmd_move)

    s = sub.add_parser("pause", help="pause koi, or one ticket")
    s.add_argument("id", nargs="?")
    s.set_defaults(fn=cmd_pause)

    s = sub.add_parser("resume", help="resume koi, or one ticket")
    s.add_argument("id", nargs="?")
    s.add_argument("--force", action="store_true", help="also ignore a usage/budget pause")
    s.set_defaults(fn=cmd_resume)

    s = sub.add_parser("usage", help="show your Claude subscription usage (free)")
    s.add_argument("--full", action="store_true")
    s.set_defaults(fn=cmd_usage)

    s = sub.add_parser("brain", help="brain upkeep without AI: `koi brain maintain`",
                       description="`maintain` adds unlisted files to the map notes, refreshes the code skeleton "
                                   "(brain.skeleton) and lists what still needs a human. koi also does this "
                                   "on its own while paused and after merges.")
    s.add_argument("action", choices=["maintain"])
    s.set_defaults(fn=cmd_brain)

    s = sub.add_parser("cost", help="spend per role, per ticket and the 5 most expensive runs")
    s.add_argument("period", nargs="?", choices=["today", "week", "month"], default="month")
    s.add_argument("--overhead", action="store_true",
                   help="multi-agent overhead per ticket and stage, split vs unsplit, parallel overlap (free)")
    s.add_argument("--json", action="store_true", help="machine-readable output (with --overhead)")
    s.set_defaults(fn=cmd_cost)

    s = sub.add_parser("digest", help="what happened and what comes next, plain text (free)")
    s.add_argument("--mark", action="store_true", help="remember now as the start of the next digest")
    s.set_defaults(fn=cmd_digest)

    s = sub.add_parser("jobs", help="routines (idle jobs and other recurring work): list, show or run one now (free)")
    s.add_argument("action", choices=["list", "show", "run"])
    s.add_argument("name", nargs="?", help="routine name (for show and run)")
    s.add_argument("--json", action="store_true", help="machine-readable output (list, show)")
    s.set_defaults(fn=cmd_jobs)

    s = sub.add_parser("issues", help="issue mirror: `koi issues sync` pushes every ticket to the git host's issues now")
    s.add_argument("action", choices=["sync"])
    s.set_defaults(fn=cmd_issues)

    s = sub.add_parser("models", help="learned model scores per role and what koi would pick now, plus the overhead section (free; the overhead section ignores --role)")
    s.add_argument("--role", help="only this role (planner, programmer, ...)")
    s.add_argument("--json", action="store_true", help="machine-readable output")
    s.set_defaults(fn=cmd_models)

    s = sub.add_parser("release", help="release the work branch: version bump, changelog, tag, push",
                       description="Merge release-branch hotfixes back, bump the version (from CHANGELOG.md "
                                   "## Unreleased unless --version), roll the changelog, commit `Release vX.Y.Z`, "
                                   "verify, fast-forward the release branch, tag and push. Never forces.")
    s.add_argument("--version", dest="version", metavar="X.Y.Z", help="release this version instead of the computed one")
    s.set_defaults(fn=cmd_release)

    s = sub.add_parser("logs", help="readable transcript of a run (run number or ticket id)", epilog=HINT)
    s.add_argument("target", nargs="?", help="run number or ticket id (a list of recent runs is shown when missing)")
    s.set_defaults(fn=cmd_logs)

    sub.add_parser("doctor", help="check the project's setup and say what to fix").set_defaults(fn=cmd_doctor)
    s = sub.add_parser("ci-check", help="replay the repo's CI locally: clean clone, scrubbed env, one run per "
                       "runtime version (exit 0 ok, 1 failed, 3 install failed, 4 runtime missing)")
    s.add_argument("--ref", default="HEAD", help="committed ref to check")
    s.add_argument("--repo", default=".", help="repository (default: current directory)")
    s.add_argument("--python", action="append", help="python version override, e.g. 3.12 (repeatable)")
    s.set_defaults(fn=cmd_ci_check)
    # hidden (no help=): used by the supervisor before it restarts on new code
    sub.add_parser("smoke", description="Read-only: print JSON saying whether every project loads with this "
                                        "code (used before a self-update restart).").set_defaults(fn=cmd_smoke)

    s = sub.add_parser("role", help="list and override agent role prompts for this project",
                       epilog="Overrides live in ~/.koi/projects/<n>/roles/NAME.md; a new NAME makes a custom role. "
                              "Agents of a role read the file on their next run.")
    s.add_argument("action", choices=["list", "edit", "reset", "diff"])
    s.add_argument("name", nargs="?", metavar="NAME", help="role name (not for list): letters, digits, - and _")
    s.add_argument("--yes", action="store_true", help="reset: also delete a custom role (one with no built-in)")
    s.set_defaults(fn=cmd_role)

    s = sub.add_parser("workflow", help="show, edit or switch the project's pipeline (stages)",
                       description="The stages a ticket goes through. `show` prints them and whether they are valid; "
                                   "`edit` opens the workflow in $VISUAL/$EDITOR and writes it only when valid; "
                                   "`preset NAME` switches to a preset. Removing a stage that tickets sit in is refused "
                                   "unless --move-to STAGE names a stage that stays; the tickets then move, with a log line. "
                                   "Nothing is deleted, and nothing changes while the engine runs one of those tickets.",
                       epilog="The workflow lives in the project file (`workflow:`); see `koi config path`.")
    s.add_argument("action", nargs="?", choices=["show", "edit", "preset"])
    s.add_argument("arg", nargs="?", metavar="NAME", choices=w.PRESETS, help="preset name (for preset only)")
    s.add_argument("--move-to", metavar="STAGE", help="edit/preset: where tickets in a removed stage go")
    s.add_argument("--stage", metavar="ID", help="edit: change only this stage (with --tool), no editor")
    s.add_argument("--tool", metavar="NAME",
                   help="edit --stage ID: the stage's agent tool (e.g. claude, codex); `default` = the project's tool")
    s.set_defaults(fn=cmd_workflow)

    s = sub.add_parser("mcp", help="manage the MCP servers agents may use (list, add, edit, remove, enable, disable, assign, import)",
                       description="The MCP server registry. Without -p the server is defined machine-wide "
                                   "(`defaults:` in koi.yaml); with -p NAME in that project. `assign` sets the "
                                   "servers one workflow stage may use (needs a project). Secret values are asked "
                                   "with a hidden prompt (or --secret-from-env) and stored only in secrets.env / "
                                   "projects/<n>.env (mode 600); they are never shown. A server marked "
                                   "--writes-outside-repo needs a person's approval per stage (y/N, or --approve).",
                       epilog="Examples: koi mcp add docs --url https://x.example/mcp --secret-header Authorization=DOCS_TOKEN | "
                              "koi mcp assign build docs -p demo | koi mcp list -p demo")
    s.add_argument("action", nargs="?", choices=["list", "add", "edit", "remove", "enable", "disable", "assign", "import"])
    s.add_argument("names", nargs="*", metavar="NAME", help="server name (assign: STAGE then SERVER names)")
    s.add_argument("--transport", choices=["stdio", "http", "sse"], help="add/edit (default stdio, or http with --url)")
    s.add_argument("--command", help="add/edit: the program of a stdio server")
    s.add_argument("--arg", action="append", help="add/edit: one argument of the command (repeat; replaces the old list)")
    s.add_argument("--url", help="add/edit: the url of an http/sse server")
    s.add_argument("--env", action="append", metavar="NAME=VALUE", help="add/edit: plain environment value (repeat)")
    s.add_argument("--header", action="append", metavar="NAME=VALUE", help="add/edit: plain header (http/sse; repeat)")
    s.add_argument("--secret-env", action="append", metavar="NAME", help="add/edit: environment variable holding a secret (repeat)")
    s.add_argument("--secret-header", action="append", metavar="HEADER=NAME", help="add/edit: header filled from the secret variable NAME (repeat)")
    s.add_argument("--secret-from-env", action="append", metavar="[NAME=]VAR",
                   help="add/edit: read a secret's value from the environment variable VAR instead of asking")
    s.add_argument("--description", help="add/edit: one line about the server")
    s.add_argument("--writes-outside-repo", dest="writes_outside_repo", action=argparse.BooleanOptionalAction, default=None,
                   help="add/edit: the server can change things outside the repository (each stage needs approval)")
    s.add_argument("--from", dest="from_file", metavar="FILE", type=Path,
                   help="import: read only this file (.toml = Codex style, otherwise JSON with mcpServers)")
    s.add_argument("--store-secrets", action="store_true",
                   help="import: copy secret values found in the source into the .env file without asking")
    s.add_argument("--approve", action="store_true", help="assign: approve writes-outside-repo servers for this stage (a person decided)")
    s.add_argument("-p", "--project", dest="project", metavar="NAME", default=argparse.SUPPRESS,
                   help="this project's level (same as the global -p NAME); without it: machine-wide (assign: the repo's project)")
    s.set_defaults(fn=cmd_mcp)

    s = sub.add_parser("skills", help="manage skills (list, add, remove, assign)",
                       description="Skills are folders with a SKILL.md that a role's runs get (see README: Skills). "
                                   "`list` shows each skill's source, the roles that get it and its token cost. "
                                   "`add PATH` copies a local folder into config/skills/ (no network). `remove NAME` "
                                   "deletes one of your own skills. `assign ROLE NAME...` sets the list for a role: "
                                   "machine-wide, or with -p NAME for one project (--clear removes it). "
                                   "`koi doctor` shows what each role gets and flags broken skills.",
                       epilog="Examples: koi skills list --json | koi skills add ~/src/my-skill | "
                              "koi skills assign programmer my-skill -p demo | koi skills assign programmer --clear")
    s.add_argument("action", nargs="?", choices=["list", "add", "remove", "assign"])
    s.add_argument("names", nargs="*", metavar="ARG", help="add: PATH; remove: NAME; assign: ROLE then skill NAMEs")
    s.add_argument("--json", action="store_true", help="list: print JSON")
    s.add_argument("--force", action="store_true", help="add: replace a user skill of the same name")
    s.add_argument("--clear", action="store_true", help="assign: remove the role's skill list")
    s.add_argument("-p", "--project", dest="project", metavar="NAME", default=argparse.SUPPRESS,
                   help="assign/list: this project's level (same as the global -p NAME); without it: machine-wide")
    s.set_defaults(fn=cmd_skills)

    s = sub.add_parser("image", help="agent image")
    s.add_argument("action", choices=["build"])
    s.add_argument("--tag")
    s.add_argument("--no-browser", action="store_true",
                   help="skip headless Chromium and the koi-shot helper (smaller image)")
    s.add_argument("--tools", metavar="LIST",
                   help="agent CLIs to install, comma-separated: claude, codex (default: claude only)")
    s.set_defaults(fn=cmd_image)

    s = sub.add_parser("update", help="update koi (installed by install.sh) to the latest release or --version",
                       description="Install the latest release tag (or --version X, or main when there are no "
                                   "tags) with the method install.sh used, rebuild changed images, restart koi "
                                   "if it was running. Reads ~/.koi/state/install.json.")
    s.add_argument("--version", dest="version", metavar="X.Y.Z", help="install this version (tag vX.Y.Z)")
    s.set_defaults(fn=cmd_update)

    s = sub.add_parser("uninstall", help="remove koi: containers, images, service, the tool; ~/.koi on request",
                       description="Stop koi, remove koi-* containers, koi-agent and dashboard images, the login "
                                   "service and the tool install. ~/.koi (tickets, history, .env tokens under config/) is kept "
                                   "unless you confirm in a terminal or pass --purge. Project repositories are "
                                   "never touched.")
    s.add_argument("--purge", action="store_true", help="also delete ~/.koi without asking")
    s.add_argument("--dry-run", action="store_true", help="only list what would be done")
    s.set_defaults(fn=cmd_uninstall)

    _SUBS.update(sub.choices)
    return p


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    from koi import migrate

    # `down` must be able to stop an old koi that blocks the migration; `doctor` reports leftovers
    # `smoke` is read-only: it must see the data exactly as it is, so it never migrates
    if args.cmd not in ("down", "doctor", "smoke", "ci-check") and migrate.run_once(lambda m: print(f"koi: {m}", file=sys.stderr)):
        return 1
    try:
        return int(args.fn(args) or 0)
    except KeyError as e:
        msg = str(e.args[0])
        hint = _hint_for(msg)
        print(f"koi: {msg}" + (f"\n{hint}" if hint else ""), file=sys.stderr)
        return 1
