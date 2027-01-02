"""`koi delete project NAME` and `koi create project NAME --restore`."""
from __future__ import annotations

import json
import sqlite3
import sys
import time

from koi import cli, config as config_mod, fixed_values, gone, paths, prompt
from koi import project_docker, project_removal as removal
from koi.board import CLOSED, Board
from koi.engine import Engine

WAIT_SECONDS = 180  # for the running koi to finish its step and let go of the project


def _fail(why) -> int:
    print(f"koi: {why}", file=sys.stderr)
    return 1


def _load(name: str):
    try:
        return config_mod.load(name)
    except Exception:  # noqa: BLE001 - broken settings: the project can still be deleted
        return None


def _query(name: str, sql: str) -> list[tuple]:
    """Read the project's database without creating or migrating it."""
    db = paths.project_db(name)
    if not db.is_file():
        return []
    try:
        con = sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True, timeout=10)
        try:
            return con.execute(sql).fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        return []


def _work(name: str, cfg) -> list[str]:
    """Open tickets, running agents and tickets done but not released."""
    stages = [s.id for s in cfg.workflow.stages] if cfg else ()
    board = paths.board_dir(name)
    open_ = [t for t in Board(board, stages).tickets() if t.status not in CLOSED] if board.is_dir() else []
    runs = _query(name, "SELECT ticket_id, role FROM runs WHERE status = 'running' ORDER BY id")
    pending = _query(name, "SELECT value FROM state WHERE key = 'unreleased_tickets'")
    try:
        unreleased = json.loads(pending[0][0] or "[]") if pending else []
    except ValueError:
        unreleased = []

    def listed(items: list[str]) -> str:
        shown = ", ".join(items[:8]) + (f" and {len(items) - 8} more" if len(items) > 8 else "")
        return f"{len(items)} ({shown})" if items else "none"

    return [f"  open tickets:            {listed([t.id for t in open_])}",
            f"  running agents:          {listed([f'{role} on {tid}' for tid, role in runs])}",
            f"  done but not released:   {listed(unreleased)}"]


def _preview(name: str, cfg, repo, purge: bool, image: str | None) -> str:
    there = config_mod.exists(name)
    lines = [f"Delete project {name}" + (" and its data, for good" if purge else "") + ":"]
    if there:
        lines += _work(name, cfg)
        lines.append("  Goes: koi stops its agents and forgets the project; the other projects go on.")
    if purge:
        lines.append("  Deleted for good: settings, .env file, board, brain, run history"
                     + (", its containers" if there else "") + (f", its agent image {image}" if image else "")
                     + (", earlier kept copies" if removal.copies(name) else "") + ".")
        lines.append(f"  Stays: the daily backups in {paths.backups_dir()} hold a copy until they are "
                     f"{fixed_values.BACKUP_KEEP} backups old.")
    else:
        lines.append(f"  Kept in {paths.removed_dir() / name}: settings, .env file, board, brain, run history"
                     " (and its agent image).")
    lines += [f"  Stays: {target}, which {link} links to." for link, target in removal.linked(name)]
    lines.append(f"  Stays: the repository {repo or '(not known)'}: no file or branch changes, nothing is pushed.")
    return "\n".join(lines)


def _listed(name: str) -> bool:
    """Does the running koi still work on the project?"""
    try:
        return name in json.loads(paths.state_json().read_text()).get("projects", {})
    except (OSError, ValueError, AttributeError):
        return False


def _let_go(name: str) -> bool:
    end = time.monotonic() + WAIT_SECONDS
    while cli._pid_alive() and _listed(name):
        if time.monotonic() > end:
            return False
        time.sleep(0.5)
    return True


def _remove(name: str, cfg) -> tuple[object, list[str]]:
    """Stop the project and move its files to a new kept copy: (the copy, what could not be done)."""
    engine, warnings = None, []
    if cfg and _query(name, "SELECT 1 FROM runs WHERE status = 'running'"):
        try:
            engine = Engine(cfg)  # made while the settings are there
        except Exception as e:  # noqa: BLE001
            warnings.append(f"could not stop its agents ({type(e).__name__}: {e})")
    copy = removal.new_copy(name)
    removal.move_settings(name, copy)
    let_go = False
    try:
        let_go = _let_go(name)
    finally:  # also on Ctrl+C: a project koi still works on keeps its settings
        if not let_go:
            removal.put_settings_back(name, copy)
    if not let_go:
        raise removal.RemovalError(f"koi is busy and did not let go of {name} in {WAIT_SECONDS} s; nothing was "
                                   "deleted: try again, or run koi down first")
    if engine:  # koi is not running, or left a run behind
        try:
            gone.end_runs(engine)
        except Exception as e:  # noqa: BLE001
            warnings.append(f"could not stop its agents ({type(e).__name__}: {e})")
    if project_docker.available():
        if why := project_docker.remove_containers(name):
            warnings.append(why)
    removal.move_data(name, copy)
    return copy, warnings


def delete_project(args) -> int:
    name, purge = args.name, args.purge
    try:
        removal.check_name(name)
        there = config_mod.exists(name)
        if not there and not purge:
            kept = removal.copies(name)[-1]
            return _fail(f"{name} is deleted already, its data is in {kept}; --purge deletes it, "
                         f"koi create project {name} --restore brings it back")
        cfg = _load(name) if there else None
        repo = removal.repo_of(name) if there else None
        removal.check_repo_outside(name, repo)
        image = project_docker.own_image(name) if purge and project_docker.available() else None
        print(_preview(name, cfg, repo, purge, image))
        if args.dry_run:
            print("Dry run: nothing was changed.")
            return 0
        if not args.yes:
            if not prompt.interactive(args):
                sys.stdout.flush()
                cli._missing("delete project", "--yes")
            question = f"Delete {name} and its data for good?" if purge else f"Delete project {name}?"
            if not prompt.confirm(question, False):
                print("nothing was changed.")
                return 0
        copy, warnings = _remove(name, cfg) if there else (None, [])
        if purge:
            if not there:  # what an interrupted delete left in place
                removal.move_data(name, removal.copies(name)[-1])
            if image and (why := project_docker.remove_image(image)):
                warnings.append(why)
            removal.purge_kept(name)
            print(f"{name} and its data are deleted.")
        else:
            print(f"{name} is deleted; its data is kept in {copy}\n"
                  f"Bring it back: koi create project {name} --restore")
        print(f"The repository was not touched: {repo or '(not known)'}")
    except removal.RemovalError as e:
        return _fail(e)
    for why in warnings:
        print(f"koi: {why}", file=sys.stderr)
    if not config_mod.projects():
        print("koi has no project now (koi create project starts one).")
    return 0


def restore_project(args) -> int:
    name = args.name
    try:
        removal.restore(name)
    except removal.RemovalError as e:
        return _fail(e)
    print(f"{name} is back: settings, board, brain and run history.")
    repo = removal.repo_of(name)
    if repo is None or not repo.is_dir():
        print(f"koi leaves it out until its repository is there: {repo or '(not known)'}")
    elif cli._pid_alive():
        print("the running koi picks it up within a few seconds")
    return 0
