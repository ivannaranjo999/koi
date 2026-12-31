"""Command handlers: koi init/up/down/dash/service/status."""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time

from koi import config as config_mod
from koi import paths
from koi import cli
from koi.commands import device_cmd, init_cmd
from koi.commands import reports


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


def create_service(args) -> int:
    from koi import service

    return service.install(start=not args.no_start, running_pid=cli._pid_alive())


def delete_service(args) -> int:
    from koi import service

    return service.uninstall()


def get_service(args) -> int:
    from koi import service

    return service.status(args.output)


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


def cmd_dash(args) -> int:
    from koi import dashboard, settings

    gcfg = config_mod.load_global()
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
        return device_cmd.pair(gcfg)
    if args.no_lan:
        print("dashboard is on this computer only again (paired devices keep their entries; revoke with `koi delete device --all`)")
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
    """`speed` facts from the supervisor's state.json while it runs; None otherwise."""
    import json

    try:
        data = json.loads(paths.state_json().read_text())
    except (OSError, ValueError):
        return None
    sp = data.get("speed") if isinstance(data, dict) else None
    return sp if isinstance(sp, dict) and (data.get("supervisor") or {}).get("running") and cli._pid_alive() else None


def _other_queues(shown: list[str]) -> list[dict]:
    """The queue snapshots of the projects the running koi serves besides `shown`: they use the same agent slots."""
    import json

    from koi import queue
    from koi.store import Store

    try:
        served = json.loads(paths.state_json().read_text())["projects"]
    except (OSError, ValueError, KeyError, TypeError):
        return []
    dbs = [paths.project_db(n) for n in served or [] if n not in shown]
    return [snap for db in dbs if db.exists() and (snap := queue.load(Store(db)))]


def live_facts(shown: list[str]) -> dict:
    """What the running koi says about its speed, for `koi status` and the digest of the projects `shown`."""
    return {"gate_info": _gate_info(), "facts": _speed_facts(), "others": _other_queues(shown)}


def cmd_status(args) -> int:
    from koi.views import status as status_view

    names = [None]
    if not args.project and len(config_mod.projects()) > 1:
        try:
            config_mod.find_project(None)  # inside a project's repo: show just that one
        except SystemExit:
            names = config_mod.projects()
    cfgs = [config_mod.load(n) if n else cli._cfg(args) for n in names]
    print(status_view.render_all([(cfg, *cli._stores(cfg)) for cfg in cfgs], bool(cli._pid_alive()), args.all,
                                 reports._digest_usage(), **live_facts([c.name for c in cfgs])))
    return 0
