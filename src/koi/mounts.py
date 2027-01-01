"""Real data for agents: read `runner.mounts`, refuse dangerous paths, make the per-run copies.

Pure host-side code (stdlib only, no AI). `normalize` -> `plan` -> `prepare` -> `write_listing`.
A `snapshot` (the default) is a copy made for each run, so an agent can never damage the original;
`ro` mounts the original read-only; `rw` mounts it writable and counts only in the project's own file
(`machine_wide`). Secret paths (`SECRET_PARTS`) are never offered, and neither is a path that contains one. See docs/data.md.
"""
from __future__ import annotations

import os
import sqlite3
import subprocess
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Iterable

from koi import mount_copy, paths
from koi.remote_data import RemoteCopy

MODES = ("snapshot", "ro", "rw")

# Parts of the home dir (and absolute paths) that hold credentials. Shared with the runner and the
# detection code: one list, so nothing else decides what is secret.
SECRET_PARTS = (
    ".ssh", ".gnupg", ".claude", ".aws", ".config/gcloud", ".azure", ".kube", ".docker",
    ".mozilla", ".config/google-chrome", ".config/chromium", "Library/Application Support/Google",
)
SECRET_ABSOLUTE = ("/var/run/docker.sock", "/run/docker.sock")


@dataclass
class Mount:
    host: Path
    mode: str = "snapshot"
    name: str = ""
    rel: str | None = None  # path inside the project repo (None = outside it)
    note: str = ""


@dataclass
class Prepared:
    source: Path  # the original on the host
    target: Path  # where the agent's copy lives (the original itself for a direct mount)
    mode: str  # mode actually used: snapshot | ro | rw
    method: str  # sqlite-backup | cp-reflink | python-copy | link | mount | tracked
    seconds: float = 0.0
    note: str = ""
    agent_rel: str | None = None  # copy path relative to the workdir (None = the original path)
    name: str = ""


# ------------------------------------------------------------------ parse
def _entry(raw: Any, key: str = "runner.mounts") -> tuple[str, str]:
    if isinstance(raw, str):
        path, mode = raw, "snapshot"
    elif isinstance(raw, dict):
        extra = set(raw) - {"path", "mode"}
        if extra:
            raise ValueError(f"{key}: unknown key {', '.join(sorted(map(str, extra)))} (use path and mode)")
        if "path" not in raw:
            raise ValueError(f"{key}: an entry needs a path: {raw!r}")
        path, mode = raw["path"], raw.get("mode", "snapshot")
    else:
        raise ValueError(f"{key}: an entry is a path or {{path, mode}}, got {raw!r}")
    if not isinstance(path, str) or not path.strip() or "\n" in path:
        raise ValueError(f"{key}: path must be non-empty text on one line, got {path!r}")
    if mode not in MODES:
        raise ValueError(f"{key}: unknown mode {mode!r} for {path} (one of {', '.join(MODES)})")
    return path.strip(), mode


def validate(raw: Any, key: str = "runner.mounts") -> None:
    """Raise ValueError for a malformed `runner.mounts` (None = not decided is fine)."""
    if raw is None:
        return
    if not isinstance(raw, list):
        raise ValueError(f"{key}: expected a list of paths or {{path, mode}}, got {raw!r}")
    for item in raw:
        _entry(item, key)


def entries(raw: Any) -> list[tuple[str, str]]:
    """`runner.mounts` as (path as written, mode). Raises ValueError like `validate`."""
    validate(raw)
    return [_entry(item) for item in raw or []]


def normalize(raw: Any, repo: Path, taken: Iterable[str] = ()) -> list[Mount]:
    """Entries -> Mounts: `~` expanded, relative paths resolved against `repo`, names made unique (also
    against `taken`, the names of the remote data sources)."""
    validate(raw)
    repo = Path(repo).resolve()
    out: list[Mount] = []
    used = set(taken)
    for item in raw or []:
        text, mode = _entry(item)
        p = Path(text).expanduser()
        p = Path(os.path.abspath(p if p.is_absolute() else repo / p))
        try:
            rel = p.resolve().relative_to(repo).as_posix()
        except ValueError:
            rel = None
        if rel == ".":
            rel = None
        base = p.name or "data"
        name, n = base, 2
        while name in used:
            name, n = f"{base}-{n}", n + 1
        used.add(name)
        out.append(Mount(host=p, mode=mode, name=name, rel=rel))
    return out


# ------------------------------------------------------------------ secrets
def _secret_roots() -> list[tuple[Path, str]]:
    home = Path.home()
    roots = [(home / part, part) for part in SECRET_PARTS]
    roots.append((paths.config_dir(), "koi's settings folder (~/.koi/config)"))
    roots.append((paths.kai_home(), "kAI's folder (~/.koi/kai)"))  # may hold its Claude login
    roots += [(Path(p), "docker socket") for p in SECRET_ABSOLUTE]
    return [(r.resolve(), why) for r, why in roots]


def is_secret(path: Path | str) -> str | None:
    """Why `path` must never be offered to an agent, or None. Also refuses a path that contains a secret."""
    return secret_place(path) or _secret_inside(_real(path))


def _real(path: Path | str) -> Path:
    return Path(os.path.abspath(Path(path).expanduser())).resolve()


def secret_place(path: Path | str) -> str | None:
    """`is_secret` by location only (home, credential folders, docker socket), without searching the folder for
    `.env` files: for callers that hide those files themselves (`koi.kai.mounts`)."""
    p = _real(path)
    home = Path.home().resolve()
    if p == Path(p.anchor):
        return "the whole filesystem"
    if p == home:
        return "the whole home directory"
    named = _secret_name(p.name)
    if named:
        return named
    for root, why in _secret_roots():
        if p == root or root in p.parents:
            return f"inside {why} (credentials)"
        if p in root.parents:
            return f"contains {why} (credentials)"
    return None


def _secret_name(name: str) -> str | None:
    if "docker.sock" in name:
        return "a docker socket (gives root on the host)"
    if name == ".env" or name.endswith(".env") or name.startswith(".env."):
        return "an .env file (holds secrets)"
    if paths.is_secret_backup(name):
        return "a koi backup with secrets"
    return None


def _secret_inside(folder: Path) -> str | None:
    """Why a folder is refused for something in it (names the file). Unreadable parts count as unsafe."""
    errors: list[OSError] = []
    for root, dirs, files in os.walk(folder, onerror=errors.append):
        links = [d for d in dirs if os.path.islink(os.path.join(root, d))]
        for name in sorted(files + links + [d for d in dirs if "docker.sock" in d]):
            why = _secret_name(name)
            if why:
                return f"contains {os.path.relpath(os.path.join(root, name), folder)}: {why}"
    for e in errors:
        if not isinstance(e, NotADirectoryError | FileNotFoundError):
            return f"cannot be checked for secrets ({e.filename}: {e.strerror})"
    return None


# ------------------------------------------------------------------ rw: only for one project, by its own file
def is_rw(item: Any) -> bool:
    """Whether an entry of `runner.mounts` asks for a writable original."""
    return isinstance(item, dict) and item.get("mode") == "rw"


def machine_wide(defaults: dict) -> dict:
    """`defaults:` of koi.yaml with every `rw` mount as `ro`: one line there must not open an original to every project."""
    runner = defaults.get("runner")
    value = runner.get("mounts") if isinstance(runner, dict) else None
    if not isinstance(value, list) or not any(map(is_rw, value)):
        return defaults
    return {**defaults, "runner": {**runner, "mounts": [{**m, "mode": "ro"} if is_rw(m) else m for m in value]}}


def refuse_machine_wide_rw(value: Any) -> None:
    """Raise ValueError for a `runner.mounts` with `rw` that is about to be written machine-wide."""
    if any(map(is_rw, value or [])):
        raise ValueError("runner.mounts: rw counts only in a project's own settings (-p NAME); machine-wide use ro")


# ------------------------------------------------------------------ plan
def plan(mounts: list[Mount]) -> tuple[list[Mount], list[tuple[Mount, str]]]:
    """(kept, dropped with reason)."""
    kept: list[Mount] = []
    dropped: list[tuple[Mount, str]] = []
    for m in mounts:
        why = is_secret(m.host)
        if why:
            dropped.append((m, f"refused: {why}"))
        elif not m.host.exists():
            dropped.append((m, "missing on this machine"))
        else:
            kept.append(m)
    return kept, dropped


# ------------------------------------------------------------------ prepare
def prepare(workdir: Path, repo_clone: Path, mounts: list[Mount], cfg_runner: Any) -> list[Prepared]:
    """Make the per-run copies (call after `plan`). Never touches the originals."""
    workdir, repo_clone = Path(workdir), Path(repo_clone)
    cap = int(getattr(cfg_runner, "mount_copy_max_mb", 500)) * 1024 * 1024
    out: list[Prepared] = []
    for m in mounts:
        if m.mode in ("ro", "rw"):
            out.append(Prepared(m.host, m.host, m.mode, "mount", 0.0, m.note, None, m.name))
            continue
        target = repo_clone / m.rel if m.rel else workdir / "data" / m.name
        agent_rel = os.path.relpath(target, workdir)
        if m.rel and not mount_copy.inside(repo_clone, target):
            out.append(Prepared(m.host, m.host, "ro", "mount", 0.0,
                                "a symlink in the run's clone leads out of it: not copied, mounted read-only", None, m.name))
            continue
        t0 = time.monotonic()
        src = m.host.resolve()  # a mount that is itself a link: copy what it leads to, not the link
        pieces: list[tuple[Path, Path]] = []
        try:
            if m.rel:  # tracked files stay as the clone has them; only what git does not track is brought over
                rels = mount_copy.untracked(src, repo_clone, m.rel)
                pieces = [(src / os.path.relpath(r, m.rel), repo_clone / r) for r in rels]
                src_root, dst_root = src.parents[len(Path(m.rel).parts) - 1], repo_clone
            else:
                rels, pieces = [], [(src, target)]
                src_root, dst_root = src, target
            if not pieces:
                out.append(Prepared(m.host, target, "snapshot", "tracked", 0.0,
                                    "tracked by git: already in the run's clone", agent_rel, m.name))
                continue
            method, size, unlinked = mount_copy.copy_pieces(pieces, cap, src_root, dst_root)
            if method is not None:
                for r in rels:
                    mount_copy.exclude(repo_clone, r)
        except (OSError, sqlite3.Error, subprocess.SubprocessError) as e:  # one bad path must not fail the run
            mount_copy.discard([dst for _src, dst in pieces])
            out.append(Prepared(m.host, m.host, "ro", "mount", time.monotonic() - t0,
                                f"could not be copied ({type(e).__name__}), mounted read-only", None, m.name))
            continue
        if method is None:
            out.append(Prepared(m.host, m.host, "ro", "mount", time.monotonic() - t0,
                                f"too big to copy ({size // 2**20} MB > {cap // 2**20} MB cap), mounted read-only",
                                None, m.name))
            continue
        notes = [f"{size // 2**20} MB, copy-on-write"] if size > cap else []
        if unlinked:
            notes.append(f"a copy without {unlinked} link(s) that lead outside it")
        note = "; ".join(notes)
        out.append(Prepared(m.host, target, "snapshot", method, time.monotonic() - t0, note, agent_rel, m.name))
    return out


def write_listing(ctx_dir: Path, prepared: list[Prepared], agent_root: str,
                  dropped: list[tuple[Mount, str]] | None = None,
                  remote: list[tuple[str, str | None, str]] | None = None) -> Path:
    """ctx/data.md: where each path is, for the agent. Paths and modes only, never contents.

    `remote`: (source name, path relative to `agent_root` or None, note) per remote data source.
    """
    lines = ["# Data you may use", ""]
    if prepared or dropped or not remote:
        lines += ["original on the host | where you find it | mode | note", "--- | --- | --- | ---"]
    for p in prepared:
        seen = p.source if p.agent_rel is None else Path(agent_root) / p.agent_rel
        note = p.note or ("a copy made for this run; changes are lost" if p.mode == "snapshot" else "")
        lines.append(f"{p.source} | {seen} | {p.mode} | {note}")
    for m, why in dropped or []:
        lines.append(f"{m.host} | (not available) | {m.mode} | {why}")
    if remote:
        lines += [""] * bool(prepared or dropped) + [
            "Data from another machine:", "", "name | where you find it | note", "--- | --- | ---"]
        lines += [f"{name} | {Path(agent_root) / rel if rel else '(not available)'} | {note}"
                  for name, rel, note in remote]
    out = Path(ctx_dir) / "data.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n")
    return out


# ------------------------------------------------------------------ one run
def reaches_original(spec_mounts: list[tuple[str, str, bool]], cfg: Any) -> bool:
    """Can the agent change an original? A writable mount, or any mount on the local runner."""
    return any(cfg.runner.kind == "local" or not read_only for _host, _path, read_only in spec_mounts)


def _remote_for_run(cfg: Any, workdir: Path, source: RemoteCopy,
                    store_event: Callable[[str, str], None]) -> tuple[str, str | None, str]:
    """This run's own copy of one remote data source, as a row for `write_listing`. Never raises.

    Always a copy or nothing, never a mount: a fetch replaces the stored copy while agents run.
    """
    if source.folder is None:
        return source.name, None, "not fetched yet"
    try:
        why = is_secret(source.folder)
        if why:
            why = f"refused: {why}"
        else:
            p, = prepare(workdir, workdir / "repo", [Mount(source.folder, name=source.name)], cfg.runner)
            if p.agent_rel is not None:
                store_event("mount_copy", f"{p.source}: mode={p.mode} method={p.method} seconds={p.seconds:.1f}"
                            + (f" ({p.note})" if p.note else ""))
                note = f"copy of remote data, fetched {source.fetched}; changes are lost"
                return source.name, p.agent_rel, "; ".join(n for n in (note, p.note) if n)
            why = p.note.removesuffix(", mounted read-only")
    except Exception as e:  # noqa: BLE001  data never stops a run
        why = f"could not be prepared ({type(e).__name__})"
    store_event("mount_error", f"remote data {source.name}: {why}")
    return source.name, None, why


def for_run(cfg: Any, workdir: Path, agent_root: str, store_event: Callable[[str, str], None],
            remote: Iterable[RemoteCopy] = ()) -> tuple[list[tuple[str, str, bool]], bool]:
    """Copies and `ctx/data.md` for one run -> (RunSpec.mounts, is there data). Never raises.

    Events: `mount_copy` per offered path (read by `koi doctor`), `mount_error` per path left out.
    """
    remote = list(remote)
    own = cfg.runner.mounts if isinstance(cfg.runner.mounts, list) else []
    if not own and not remote:
        return [], False
    try:
        kept, dropped = plan(normalize(own, cfg.repo, [r.name for r in remote]))
        for m, why in dropped:
            store_event("mount_error", f"{m.host}: {why}")
        prepared: list[Prepared] = []
        for m in kept:  # one at a time: a failure loses only its own path
            try:
                p, = prepare(workdir, workdir / "repo", [m], cfg.runner)
                if p.agent_rel is None:  # mounted, not copied: the runner puts it under data/<name>
                    if cfg.runner.kind == "docker" and ":" in f"{p.source}{p.name}":
                        raise ValueError("a path with `:` cannot be mounted in a container")
                    note = p.note
                    if cfg.runner.kind == "local" and p.mode == "ro":
                        note = "; ".join(n for n in (note, "local runner: read-only is not enforced") if n)
                    p = replace(p, agent_rel=f"data/{p.name}", note=note)
                prepared.append(p)
                store_event("mount_copy", f"{p.source}: mode={p.mode} method={p.method} seconds={p.seconds:.1f}"
                            + (f" ({p.note})" if p.note else ""))
            except Exception as e:  # noqa: BLE001  data never stops a run
                dropped.append((m, f"could not be prepared ({type(e).__name__})"))
                store_event("mount_error", f"{m.host}: {type(e).__name__}: {e}")
        rows = [_remote_for_run(cfg, workdir, r, store_event) for r in remote]
        write_listing(workdir / "ctx", prepared, agent_root, dropped, rows)
        spec_mounts = [(str(p.source), f"{agent_root}/{p.agent_rel}", p.mode == "ro")
                       for p in prepared if p.mode in ("ro", "rw")]
        return spec_mounts, bool(prepared or rows)
    except Exception as e:  # noqa: BLE001  data never stops a run
        store_event("mount_error", f"data mounts skipped: {type(e).__name__}: {e}")
        return [], False
