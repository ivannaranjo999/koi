"""One-time migration of the old flat ~/.koi layout to config/ projects/ state/ (see paths.py).

Old layout: config.yaml, state.json, koi.pid, koi.log, global.db, requests/, and per project
<n>/{koi.yaml,.env,board/,runs/,koi.db,roles/}. Safe (refuses while koi or a run is alive, never
overwrites; runs left `running` by a crashed koi do not block) and idempotent. Unknown per-project
items (brain/, brain-pending/, notes...) move to projects/<n>/; a yaml-less folder holding only brain
dirs is a future project's brain. Regenerated files (state.json, koi.pid, koi.log) written by a new
koi do not block it. Never prints secret values.
"""

from __future__ import annotations

import datetime as dt
import os
import shutil
import sqlite3
import subprocess
import tarfile
from pathlib import Path
from typing import Callable

from koi import paths

SHARED_KEYS = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "TELEGRAM_BOT_TOKEN")
RESERVED = {"config", "projects", "state", "venv", "kai"}
_BRAIN_DIRS = {"brain", "brain-pending"}
_DB_SIDECARS = ("koi.db-wal", "koi.db-shm", "koi.db-journal")
# Per-project items with a dedicated destination; anything else moves to projects/<n>/<same name>.
_PROJECT_KNOWN = {"koi.yaml", ".env", "board", "roles", "runs", "koi.db", *_DB_SIDECARS}
# Top-level items of the old layout (covered by the "start koi to migrate" message).
_OLD_TOP = {"config.yaml", "state.json", "koi.pid", "koi.log", "global.db", "requests", "README.md"}

README = """\
# ~/.koi

koi keeps everything here (set KOI_HOME to use another directory).

- config/            settings you may edit: koi.yaml, secrets.env (shared secrets, mode 600),
                     projects/<n>.yaml and projects/<n>.env (per project)
- projects/<n>/      what you read: board/ (tickets, handoffs), brain/, roles/ (prompt overrides)
- state/             what koi writes: koi.db, state.json, koi.pid, install.json, requests/,
                     logs/koi.log, projects/<n>/{koi.db,runs/}
- venv/              private Python environment, only when install.sh needed one

Deleting state/ loses run history and costs, never your tickets or settings.
"""


class MigrationError(Exception):
    pass


def _old_projects(home: Path) -> list[Path]:
    if not home.is_dir():
        return []
    return sorted(d for d in home.iterdir()
                  if d.is_dir() and d.name not in RESERVED and (d / "koi.yaml").is_file())


def _brain_only_dirs(home: Path) -> list[Path]:
    """Folders without koi.yaml holding only brain/ and/or brain-pending/: a brain for a future project."""
    if not home.is_dir():
        return []
    out = []
    for d in sorted(home.iterdir()):
        if not d.is_dir() or d.is_symlink() or d.name in RESERVED or (d / "koi.yaml").is_file():
            continue
        names = {e.name for e in d.iterdir()}
        if names and names <= _BRAIN_DIRS:
            out.append(d)
    return out


def detect(home: Path | None = None) -> bool:
    """True when old-layout files are present."""
    home = home or paths.home()
    return (home / "config.yaml").is_file() or bool(_old_projects(home)) or bool(_brain_only_dirs(home))


def write_readme(home: Path | None = None) -> None:
    home = home or paths.home()
    f = home / "README.md"
    try:
        if f.is_file() and f.read_text() == README:
            return
        home.mkdir(parents=True, exist_ok=True)
        f.write_text(README)
    except OSError:
        pass  # a read-only home must not stop koi


def old_pid_path(home: Path | None = None) -> Path:
    """Pid file of a koi started before the migration (old layout). `koi down` checks it too."""
    return (home or paths.home()) / "koi.pid"


def _pid_alive(pid_file: Path) -> bool:
    try:
        pid = int(pid_file.read_text().strip())
    except (OSError, ValueError):
        return False
    if pid == os.getpid():
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _handle_alive(handle: str | None, workdir: str | None) -> bool:
    """Is the run behind a runner handle still going? Mirrors runners/local.py and docker.py poll()."""
    if not handle:
        return False  # koi stopped between recording the run and starting it: nothing runs
    if workdir and (Path(workdir) / "out" / "exit_code").exists():
        return False
    if handle.startswith("pid:"):
        try:
            pid = int(handle.split(":", 1)[1])
            os.kill(pid, 0)
        except (ValueError, ProcessLookupError):
            return False
        except PermissionError:
            return True
        try:
            cmd = Path(f"/proc/{pid}/cmdline").read_bytes()
        except OSError:
            return True  # cannot tell: assume it is ours
        return b"run.sh" in cmd  # otherwise the pid was reused after a reboot
    try:
        proc = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}}", handle],
                              capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return False  # no docker: no container can be running
    return proc.returncode == 0 and proc.stdout.strip() == "true"


def _running(db: Path) -> tuple[list[int], list[int]]:
    """Ids of runs marked running in an old project DB, split into (live, stale).
    Stale rows were left behind by a koi that crashed or a machine that rebooted."""
    live: list[int] = []
    stale: list[int] = []
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)
        try:
            rows = con.execute("SELECT id, handle, workdir FROM runs WHERE status = 'running'").fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        return live, stale  # no readable runs table: nothing running
    for rid, handle, workdir in rows:
        (live if _handle_alive(handle, workdir) else stale).append(rid)
    return live, stale


def _read_env(f: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in f.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            k = k.strip().removeprefix("export ").strip()
            out[k] = v.strip().strip("'\"")
    return out


def _strip_keys(f: Path, keys: set[str]) -> None:
    kept = []
    for line in f.read_text().splitlines():
        s = line.strip().removeprefix("export ").strip()
        if "=" in s and not s.startswith("#") and s.split("=", 1)[0].strip() in keys:
            continue
        kept.append(line)
    f.write_text("\n".join(kept) + ("\n" if kept else ""))


def _plan(home: Path) -> list[tuple[Path, Path]]:
    moves: list[tuple[Path, Path]] = []

    def add(src: Path, dst: Path) -> None:
        if src.exists() or src.is_symlink():
            moves.append((src, dst))

    cfg, st = home / "config", home / "state"
    add(home / "config.yaml", cfg / "koi.yaml")
    add(home / "global.db", st / "koi.db")
    add(home / "state.json", st / "state.json")
    add(home / "koi.pid", st / "koi.pid")
    add(home / "requests", st / "requests")
    add(home / "koi.log", st / "logs" / "koi.log")
    for d in _old_projects(home):
        n = d.name
        add(d / "koi.yaml", cfg / "projects" / f"{n}.yaml")
        add(d / ".env", cfg / "projects" / f"{n}.env")
        add(d / "board", home / "projects" / n / "board")
        add(d / "roles", home / "projects" / n / "roles")
        add(d / "runs", st / "projects" / n / "runs")
        add(d / "koi.db", st / "projects" / n / "koi.db")
        for side in _DB_SIDECARS:
            add(d / side, st / "projects" / n / side)
        for e in sorted(d.iterdir()):
            if e.name not in _PROJECT_KNOWN:
                add(e, home / "projects" / n / e.name)
    for d in _brain_only_dirs(home):
        for e in sorted(d.iterdir()):
            add(e, home / "projects" / d.name / e.name)
    return moves


def _regenerated(home: Path, moves: list[tuple[Path, Path]]) -> tuple[list[tuple[Path, Path]], list[Callable[[], None]]]:
    """Drop conflicts that a new koi regenerated (state.json, koi.pid, koi.log) from the move list and
    return the actions that resolve them; run those only after the conflict check passed."""
    st = home / "state"
    keep: list[tuple[Path, Path]] = []
    actions: list[Callable[[], None]] = []
    for src, dst in moves:
        if (dst.exists() or dst.is_symlink()) and src.parent == home and src.is_file() and not src.is_symlink():
            if src.name in ("state.json", "koi.pid") and dst == st / src.name:
                actions.append(lambda s=src: s.unlink())  # the new one wins
                continue
            if src.name == "koi.log" and dst == st / "logs" / "koi.log":
                actions.append(lambda s=src, d=dst: _keep_old_log(s, d))
                continue
        keep.append((src, dst))
    return keep, actions


def _keep_old_log(src: Path, dst: Path) -> None:
    target = dst.with_name("koi.log.pre-migration")
    i = 0
    while target.exists() or target.is_symlink():
        i += 1
        target = dst.with_name(f"koi.log.pre-migration-{i}")
    shutil.move(str(src), str(target))


def _backup(home: Path, moves: list[tuple[Path, Path]], log: Callable[[str], None]) -> None:
    files = [s for s, _ in moves if s.is_file() and (s.suffix in (".yaml", ".env") or s.name == ".env")]
    if not files:
        return
    st = home / "state"
    st.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    tar = st / f"backup-{stamp}.tar.gz"
    fd = os.open(tar, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as raw, tarfile.open(fileobj=raw, mode="w:gz") as t:
        for f in files:
            t.add(f, arcname=str(f.relative_to(home)))
    tar.chmod(0o600)
    log(f"backed up old config files to {tar}")


def migrate(log: Callable[[str], None] = print, home: Path | None = None) -> bool:
    """Move an old-layout home to the new layout. Returns True when something moved.
    Raises MigrationError (nothing moved) when unsafe."""
    home = home or paths.home()
    if not detect(home):
        return False
    # --- safety checks, before anything moves
    if _pid_alive(old_pid_path(home)):
        raise MigrationError("an older koi is still running (see koi.pid). Stop it with `koi down` "
                             "(or end that process), then try again.")
    projects = _old_projects(home)
    stale: dict[str, list[int]] = {}
    for d in projects:
        if (d / "koi.db").is_file():
            live, stale[d.name] = _running(d / "koi.db")
            if live:
                raise MigrationError(f"project {d.name} still has a run in progress (run {live[0]}). "
                                     "Wait until it finishes (or stop it), then try again.")
    brain_only = _brain_only_dirs(home)
    moves, resolve = _regenerated(home, _plan(home))
    for src, dst in moves:
        if dst.exists() or dst.is_symlink():
            raise MigrationError(f"cannot migrate: {dst} already exists (old file: {src}). "
                                 "Resolve the conflict by hand; nothing was moved.")
    shared_dst = home / "config" / "secrets.env"
    shared: dict[str, str] = {}
    if not shared_dst.exists():
        for d in projects:
            if (d / ".env").is_file():
                found = {k: v for k, v in _read_env(d / ".env").items() if k in SHARED_KEYS and v}
                if found:
                    shared = found
                    break
    _backup(home, moves, log)
    # --- move
    for act in resolve:
        act()
    if resolve:
        log("state.json/koi.pid already written by the new koi were kept; old koi.log kept as "
            "state/logs/koi.log.pre-migration")
    for src, dst in moves:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        log(f"moved {src} -> {dst}")
    if shared:
        paths.ensure_secret_file(shared_dst, "".join(f"{k}={v}\n" for k, v in shared.items()))
        log(f"created {shared_dst} (keys: {', '.join(shared)})")
    for d in projects:
        n = d.name
        env = home / "config" / "projects" / f"{n}.env"
        if env.is_file():
            if shared:
                same = {k for k, v in _read_env(env).items() if shared.get(k) == v}
                if same:
                    _strip_keys(env, same)
            env.chmod(0o600)
        db = home / "state" / "projects" / n / "koi.db"
        if db.is_file():
            old_prefix, new_prefix = str(d / "runs"), str(home / "state" / "projects" / n / "runs")
            con = sqlite3.connect(db, timeout=30)
            try:
                con.execute("UPDATE runs SET workdir = ? || substr(workdir, ?) WHERE workdir = ? OR workdir LIKE ? ESCAPE '\\'",
                            (new_prefix, len(old_prefix) + 1, old_prefix,
                             old_prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "/%"))
                # Stale runs: the new koi reconciles those with a handle (lost run: interrupted, restarted);
                # one without a handle never started, so close it here.
                for rid in stale.get(n, []):
                    con.execute("UPDATE runs SET status = 'interrupted', outcome = 'host_restart', "
                                "ended_at = COALESCE(ended_at, ?) WHERE id = ? AND status = 'running' "
                                "AND (handle IS NULL OR handle = '')",
                                (dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), rid))
                    log(f"project {n}: run {rid} was left running by a stopped koi; it will be marked "
                        "interrupted and restarted")
                con.commit()
            except sqlite3.Error as e:
                log(f"warning: could not update runs in {db}: {e}")
            finally:
                con.close()
        try:
            d.rmdir()  # only when emptied (should always be: every entry moved)
        except OSError:
            pass
    for d in brain_only:
        try:
            d.rmdir()
        except OSError:
            pass
    return bool(moves or resolve)


def unknown_leftovers(home: Path | None = None) -> list[tuple[str, str]]:
    """(name, suggested fix) of items in ~/.koi outside config/ projects/ state/ kai/ README.md venv/ that the
    old-layout message does not already cover (for `koi doctor`)."""
    home = home or paths.home()
    if not home.is_dir():
        return []
    old = {d.name for d in _old_projects(home)}
    brain_only = {d.name for d in _brain_only_dirs(home)}
    out = []
    for e in sorted(home.iterdir()):
        if e.name in RESERVED or e.name in _OLD_TOP or e.name in old:
            continue
        if e.name in brain_only:
            out.append((e.name, f"`koi up` migrates it to projects/{e.name}/brain"))
        else:
            out.append((e.name, "move into projects/<name>/ or delete if unused"))
    return out


def leftovers(home: Path | None = None) -> list[str]:
    """Names of old-layout files still present (for `koi doctor`)."""
    home = home or paths.home()
    out = [p.name for p in (home / "config.yaml",) if p.is_file()]
    out += [f"{d.name}/koi.yaml" for d in _old_projects(home)]
    return out


def run_once(log: Callable[[str], None] = print) -> int:
    """CLI hook: migrate, refresh README.md. Returns a process exit code (0 = fine)."""
    import sys

    try:
        migrate(log)
    except MigrationError as e:
        print(f"koi: {e}", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"koi: migration of {paths.home()} failed: {e}", file=sys.stderr)
        return 1
    write_readme()
    return 0
