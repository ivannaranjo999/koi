"""Command handlers: koi init/up/down/dash/service/project/status."""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time

from koi import config as config_mod
from koi import ops
from koi import paths
from koi import prompt
from koi import cli, first_tool
from koi.commands import data_init, init_cmd
from koi.commands.reports import _digest_usage


def cmd_init(args) -> int:
    return init_cmd.run(args)


def cmd_up(args) -> int:
    from koi import supervisor

    pid = cli._pid_alive()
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
        return service.install(start=not args.no_start, running_pid=cli._pid_alive())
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


def _stop_kai() -> None:
    """`koi down` ends the kAI container too. Without Docker there is none, so nothing is said."""
    from koi.kai import container

    try:
        if container.stop():
            print("kAI stopped (its chats are kept)")
    except OSError:
        pass


def cmd_down(args) -> int:
    _stop_kai()  # first, so every way out below has done it
    pid = cli._pid_alive()
    if not pid:
        print("koi is not running")
        _stop_dashboard()
        return 0
    os.kill(pid, signal.SIGTERM)
    for _ in range(120):
        if not cli._pid_alive():
            print("koi stopped")
            _stop_kai()  # again: koi may have finished starting it for the dashboard while it was stopping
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
        from koi import textfmt

        rows = devices.list_devices()
        if not rows:
            return textfmt.empty("No paired devices.")
        print(textfmt.table(["ID", "NAME", "EXPIRES"],
                            [(d.get("id"), d.get("label") or "-",
                              time.strftime("%Y-%m-%d", time.localtime(d.get("expires") or 0))) for d in rows]))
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
            states = json.loads(state_path().read_text()).get("projects", {}) if cli._pid_alive() else {}
        except (OSError, ValueError):
            states = {}
        rows = config_mod.projects()
        from koi import textfmt

        if not rows:
            return textfmt.empty("No projects yet: koi project new NAME --idea \"...\", or koi init in a repo.")
        out = []
        for name in rows:
            try:
                cfg = config_mod.load(name)
                st = states.get(cfg.name, {})
                out.append((cfg.name, st.get("state", "stopped" if not cli._pid_alive() else "?"), cfg.billing.mode,
                            "koi" if cfg.git.auto_merge else "you", str(cfg.repo)))
            except Exception as e:
                out.append((name, "error", "-", "-", textfmt.plain(str(e))))
        print(textfmt.table(["NAME", "STATE", "BILLING", "MERGES", "REPO"], out))
        return 0
    try:
        if args.action == "new":
            if args.target is None:
                if not prompt.interactive(args):
                    cli._missing("project", "target")
                while True:
                    args.target = prompt.ask("Project name")
                    try:
                        projects.check_name(args.target)
                        break
                    except projects.ProjectError as e:
                        print(f"  {e}")
                if args.idea is None:
                    args.idea = prompt.ask_multiline("First idea for the planner (empty = none)") or None
            projects.check_name(args.target)
            try:
                tool, local = first_tool.resolve(args, prompt.interactive(args) and not args.yes)
            except ValueError as e:
                raise projects.ProjectError(str(e)) from None
            pdir = projects.new_project(args.target, args.idea, auto_merge=not args.no_auto_merge, tool=tool, local=local)
            print(f"created {pdir.name}: repo {config_mod.load(pdir.name).repo}"
                  + f"; AI tool {tool}" + ("; idea queued for the planner" if args.idea else ""))
            from koi import wizard

            wizard.report(pdir, bool(cli._pid_alive()))
        else:
            args.billing = "subscription"
            return data_init.add_project(args, args.target)
    except projects.ProjectError as e:
        print(f"koi: {e}", file=sys.stderr)
        return 1
    if cli._pid_alive():
        print("the running koi picks it up within a few seconds")
    return 0


def _gate_info():
    """`gate_info` from the supervisor's state.json while it runs; None when missing, old or stale."""
    import json

    try:
        data = json.loads(paths.state_json().read_text())
    except (OSError, ValueError):
        return None
    info = data.get("gate_info") if isinstance(data, dict) else None
    return info if isinstance(info, dict) and (data.get("supervisor") or {}).get("running") and cli._pid_alive() else None


def _speed_facts():
    """`speed` facts (T-299) from the supervisor's state.json while it runs; None otherwise."""
    import json

    try:
        data = json.loads(paths.state_json().read_text())
    except (OSError, ValueError):
        return None
    sp = data.get("speed") if isinstance(data, dict) else None
    return sp if isinstance(sp, dict) and (data.get("supervisor") or {}).get("running") and cli._pid_alive() else None


def cmd_status(args) -> int:
    if not args.project and len(config_mod.projects()) > 1:
        try:
            config_mod.find_project(None)  # inside a project's repo: show just that one
        except SystemExit:
            from koi.textfmt import plain
            from koi.views import status as status_view

            gi, sp, alive = _gate_info(), _speed_facts(), bool(cli._pid_alive())
            blocks = []
            for name in config_mod.projects():
                cfg = config_mod.load(name)
                store, board = cli._stores(cfg)
                blocks.append(status_view.render(cfg, store, board, alive, args.all, usage=_digest_usage(),
                                                 gate_info=gi, speed=sp))
            print("\n\n".join(blocks))
            if alive:  # the sentence is about the whole koi: once, not under every project (T-299)
                print("\nAll projects: " + plain(ops.all_projects_speed(gi, sp)))
            return 0
    from koi.views import status as status_view

    cfg = cli._cfg(args)
    store, board = cli._stores(cfg)
    print(status_view.render(cfg, store, board, bool(cli._pid_alive()), args.all, usage=_digest_usage(),
                             gate_info=_gate_info(), speed=_speed_facts()))
    return 0
