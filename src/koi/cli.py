"""The `koi` command."""

from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from koi import __version__, config as config_mod, ops
from koi.board import STATUSES, Board, normalize_id

def _cfg(args) -> config_mod.Config:
    return config_mod.find_project(getattr(args, "project", None))


def _engine(cfg):
    from koi.engine import Engine

    return Engine(cfg)


def _pid_alive(cfg) -> int | None:
    try:
        pid = int(cfg.pid_path.read_text().strip())
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------- commands
def cmd_init(args) -> int:
    repo = Path(args.repo or ".").resolve()
    if not (repo / ".git").exists():
        print(f"koi: {repo} is not a git repository", file=sys.stderr)
        return 1
    name = args.name or repo.name
    pdir = config_mod.koi_home() / name
    if (pdir / "koi.yaml").exists():
        print(f"koi: project {name!r} already exists at {pdir}")
        return 1
    pdir.mkdir(parents=True)
    (pdir / "koi.yaml").write_text(
        config_mod.TEMPLATE.format(name=name, repo=repo, billing=args.billing, runner=args.runner))
    env = pdir / ".env"
    env.write_text(
        "# Secrets for koi. Only the ones you need.\n"
        "# Subscription + docker runner: run `claude setup-token` and paste the token here.\n"
        "CLAUDE_CODE_OAUTH_TOKEN=\n"
        "# API mode:\nANTHROPIC_API_KEY=\n"
        "# Optional: open pull requests (fine-grained token, this repo only, Contents + Pull requests).\nGITHUB_TOKEN=\n"
        "# Optional: Telegram notifications.\nTELEGRAM_BOT_TOKEN=\n")
    env.chmod(0o600)
    Board(pdir / "board").ensure()
    print(f"Created koi project {name!r}\n  config: {pdir / 'koi.yaml'}\n  secrets: {env}\n  board: {pdir / 'board'}")
    if args.runner == "docker":
        print("Next: `koi image build`, add your token to .env, then `koi goal \"...\"` and `koi up`.")
    else:
        print("Next: `koi goal \"...\"` and `koi up`.")
    return 0


def cmd_up(args) -> int:
    cfg = _cfg(args)
    pid = _pid_alive(cfg)
    if pid:
        print(f"koi is already running for {cfg.name} (pid {pid})")
        return 1
    if args.detach:
        log = cfg.dir / "koi.log"
        with open(log, "ab") as fh:
            proc = subprocess.Popen([sys.executable, "-m", "koi", "-p", cfg.name, "up"], stdout=fh, stderr=fh,
                                    stdin=subprocess.DEVNULL, start_new_session=True)
        print(f"koi is up for {cfg.name} (pid {proc.pid}); log: {log}")
        return 0
    cfg.pid_path.write_text(str(os.getpid()))
    try:
        engine = _engine(cfg)
        if args.once:
            engine.tick()
        else:
            engine.run_forever()
    finally:
        cfg.pid_path.unlink(missing_ok=True)
    return 0


def cmd_down(args) -> int:
    cfg = _cfg(args)
    pid = _pid_alive(cfg)
    if not pid:
        print("koi is not running")
        return 0
    os.kill(pid, signal.SIGTERM)
    for _ in range(120):
        if not _pid_alive(cfg):
            print("koi stopped")
            return 0
        time.sleep(0.5)
    print(f"koi (pid {pid}) is still stopping its runs; check `koi status`")
    return 1


def _stores(cfg):
    from koi.store import Store

    return Store(cfg.db_path), Board(cfg.board_dir)


def cmd_status(args) -> int:
    cfg = _cfg(args)
    store, board = _stores(cfg)
    print(ops.status_text(cfg, store, board, bool(_pid_alive(cfg)), args.all))
    return 0


def cmd_goal(args) -> int:
    cfg = _cfg(args)
    print(ops.create_goal(Board(cfg.board_dir), " ".join(args.text), args.details, args.priority))
    return 0


def cmd_new(args) -> int:
    cfg = _cfg(args)
    body = Path(args.body_file).read_text() if args.body_file else ""
    deps = [normalize_id(d) for d in args.depends.split(",")] if args.depends else []
    t = Board(cfg.board_dir).create(" ".join(args.title), body, status=args.status, role=args.role,
                                    priority=args.priority, depends_on=deps)
    print(f"{t.id} created [{t.status}] {t.path}")
    return 0


def cmd_show(args) -> int:
    cfg = _cfg(args)
    store, board = _stores(cfg)
    print(ops.show_text(cfg, board, store, args.id))
    return 0


def cmd_set_status(args, status: str, note: str) -> int:
    print(ops.set_status(Board(_cfg(args).board_dir), args.id, status, note))
    return 0


def cmd_retry(args) -> int:
    print(ops.retry(Board(_cfg(args).board_dir), args.id, args.note, args.to))
    return 0


def cmd_move(args) -> int:
    return cmd_set_status(args, args.status, f"moved to {args.status}")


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
    print(ops.usage_text(u, args.full))
    return 0 if u else 1


def cmd_cost(args) -> int:
    cfg = _cfg(args)
    store, board = _stores(cfg)
    print(ops.cost_text(cfg, store, board, args.period))
    return 0


def cmd_logs(args) -> int:
    from koi.store import Store

    cfg = _cfg(args)
    store = Store(cfg.db_path)
    target = args.target
    run = store.run(int(target)) if target.isdigit() else (store.runs(normalize_id(target), 1) or [None])[0]
    if not run:
        print("no such run")
        return 1
    path = Path(run["workdir"]) / "out" / "stream.jsonl"
    from koi.transcript import render

    print(render(path))
    return 0


def cmd_doctor(args) -> int:
    from koi import doctor

    text, code = doctor.doctor(_cfg(args))
    print(text)
    return code


def cmd_image(args) -> int:
    from koi.runners.docker import build_image

    cfg = _cfg(args) if config_mod.projects() else None
    return build_image(args.tag or (cfg.runner.image if cfg else "koi-agent:latest"))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="koi", description="A self-hosted software team of Claude Code agents.")
    p.add_argument("-p", "--project", help="project name (default: the one whose repo you are in)")
    p.add_argument("--version", action="version", version=f"koi {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init", help="set up koi for a git repository")
    s.add_argument("repo", nargs="?")
    s.add_argument("--name")
    s.add_argument("--billing", choices=["subscription", "api"], default="subscription")
    s.add_argument("--runner", choices=["docker", "local"], default="docker")
    s.set_defaults(fn=cmd_init)

    s = sub.add_parser("up", help="start the coordinator")
    s.add_argument("-d", "--detach", action="store_true", help="run in the background")
    s.add_argument("--once", action="store_true", help="run a single tick (debugging)")
    s.set_defaults(fn=cmd_up)

    sub.add_parser("down", help="stop the coordinator and its runs").set_defaults(fn=cmd_down)

    s = sub.add_parser("status", help="tickets, runs and recent events")
    s.add_argument("-a", "--all", action="store_true", help="include done tickets")
    s.set_defaults(fn=cmd_status)

    s = sub.add_parser("goal", help="add a goal for the planner")
    s.add_argument("text", nargs="+")
    s.add_argument("--details")
    s.add_argument("--priority", type=int, default=3)
    s.set_defaults(fn=cmd_goal)

    s = sub.add_parser("new", help="add a ticket")
    s.add_argument("title", nargs="+")
    s.add_argument("--body-file")
    s.add_argument("--status", choices=["backlog", "planned"], default="backlog")
    s.add_argument("--role", default="auto")
    s.add_argument("--priority", type=int, default=3)
    s.add_argument("--depends", help="comma-separated ticket ids")
    s.set_defaults(fn=cmd_new)

    s = sub.add_parser("show", help="show a ticket, its latest handoff and runs")
    s.add_argument("id")
    s.set_defaults(fn=cmd_show)

    s = sub.add_parser("retry", help="send a ticket back to work (after needs_human)")
    s.add_argument("id")
    s.add_argument("--to", choices=["backlog", "planned", "in_progress", "review", "testing"])
    s.add_argument("--note", help="add a note for the agents")
    s.set_defaults(fn=cmd_retry)

    s = sub.add_parser("done", help="mark a ticket done")
    s.add_argument("id")
    s.set_defaults(fn=lambda a: cmd_set_status(a, "done", "marked done"))

    s = sub.add_parser("move", help="set a ticket's status")
    s.add_argument("id")
    s.add_argument("status", choices=STATUSES)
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

    s = sub.add_parser("cost", help="spend per role")
    s.add_argument("period", nargs="?", choices=["today", "week", "month"], default="month")
    s.set_defaults(fn=cmd_cost)

    s = sub.add_parser("logs", help="readable transcript of a run (run number or ticket id)")
    s.add_argument("target")
    s.set_defaults(fn=cmd_logs)

    sub.add_parser("doctor", help="check the project's setup and say what to fix").set_defaults(fn=cmd_doctor)

    s = sub.add_parser("image", help="agent image")
    s.add_argument("action", choices=["build"])
    s.add_argument("--tag")
    s.set_defaults(fn=cmd_image)

    args = p.parse_args(argv)
    try:
        return int(args.fn(args) or 0)
    except KeyError as e:
        print(f"koi: {e.args[0]}", file=sys.stderr)
        return 1
