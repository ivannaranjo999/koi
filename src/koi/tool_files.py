"""The person's own files a project tool is built from (`files:` of `koi.project_tools`).

`read` looks at the declared paths on the host and hashes what is in them; it copies nothing. `provide` puts an approved
copy into the build context (`files/<hash>/`). The Dockerfile names that folder, so other content is another Dockerfile
and needs a new yes, and a copy that no longer has its hash is never built from. Every problem is a RuntimeError with one
sentence."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
from dataclasses import dataclass
from pathlib import Path

from koi import mounts
from koi.project_tools import ProjectTool, shown

MAX_ENTRIES, MAX_MB = 5000, 100  # of one tool
_OURS = re.compile(r"[0-9a-f]{64}(\.new)?")  # what koi may delete in the folder of the copies


@dataclass(frozen=True)
class Bundle:
    """What the declared files of one tool hold now."""
    roots: tuple[Path, ...]
    hash: str
    count: int
    size: int


def _resolved(text: str, repo: Path) -> Path:
    p = Path(text).expanduser()
    return Path(os.path.abspath(p if p.is_absolute() else Path(repo) / p))


def _stop(e: OSError) -> None:
    raise e


def _entries(roots: list[Path]) -> list[tuple[str, Path, os.stat_result]]:
    """(name in the copy, path, lstat) of everything at and below `roots`, in a fixed order."""
    out, size = [], 0

    def add(root: Path, path: Path) -> None:
        nonlocal size
        st = path.lstat()
        if stat.S_ISLNK(st.st_mode):
            target = os.readlink(path)
            if os.path.isabs(target) or not path.resolve().is_relative_to(root.resolve()):
                raise RuntimeError(f"{shown(str(path))} is a link that leads out of {shown(str(root))}")
        elif stat.S_ISREG(st.st_mode):
            size += st.st_size
        elif not stat.S_ISDIR(st.st_mode):
            raise RuntimeError(f"{shown(str(path))} is not a file, a folder or a link")
        out.append((path.relative_to(root.parent).as_posix(), path, st))
        if len(out) > MAX_ENTRIES or size > MAX_MB * 1024 * 1024:
            raise RuntimeError(f"too large: a tool can have at most {MAX_ENTRIES} files and {MAX_MB} MB")

    for root in roots:
        add(root, root)
        if root.is_dir():
            for folder, dirs, files in os.walk(root, onerror=_stop):
                for name in (*dirs, *files):
                    add(root, Path(folder) / name)
    return sorted(out, key=lambda e: os.fsencode(e[0]))


def _hash(entries: list[tuple[str, Path, os.stat_result]]) -> str:
    """Of names, contents, links and whether a file can be executed; not of owners, times or other rights."""
    total = hashlib.sha256()
    for name, path, st in entries:
        kind, content = "d", ""
        if stat.S_ISLNK(st.st_mode):
            kind, content = "l", hashlib.sha256(os.fsencode(os.readlink(path))).hexdigest()
        elif stat.S_ISREG(st.st_mode):
            kind = "x" if st.st_mode & stat.S_IXUSR else "f"
            with path.open("rb") as f:
                content = hashlib.file_digest(f, "sha256").hexdigest()
        total.update(b"\0".join((kind.encode(), os.fsencode(name), content.encode())) + b"\n")
    return total.hexdigest()


def _bundle(tool: ProjectTool, repo: Path) -> Bundle:
    roots = [_resolved(text, repo) for text in tool.files]
    for root in roots:
        if root.is_symlink():
            raise RuntimeError(f"{shown(str(root))} is a link; declare the path it leads to")
        if why := mounts.secret_place(root):
            raise RuntimeError(f"{shown(str(root))} is refused: {why}")
        if not root.exists():
            raise RuntimeError(f"{shown(str(root))} does not exist")
    names = [r.name for r in roots]
    if twice := next((n for n in names if names.count(n) > 1), None):
        raise RuntimeError(f"two paths end in {shown(twice)}; the copy has room for one")
    entries = _entries(roots)  # first: it stops at a folder that is too large
    for root in roots:
        if why := mounts.is_secret(root):
            raise RuntimeError(f"{shown(str(root))} is refused: {shown(why)}")
    plain = [st for _, _, st in entries if not stat.S_ISDIR(st.st_mode)]
    return Bundle(tuple(roots), _hash(entries), len(plain), sum(st.st_size for st in plain))


def read(tools: list[ProjectTool], repo: Path) -> dict[str, Bundle]:
    """{tool name: what its files hold now}, for the tools that have some."""
    out = {}
    for tool in tools:
        if tool.files:
            try:
                out[tool.name] = _bundle(tool, repo)
            except OSError as e:
                raise RuntimeError(f"project tool {tool.name}: files: {shown(str(e.filename))} cannot be read: {e.strerror}") from None
            except RuntimeError as e:
                raise RuntimeError(f"project tool {tool.name}: files: {e}") from None
    return out


# ------------------------------------------------------------------ the approved copy in the build context
def _is(folder: Path, wanted: str) -> bool:
    try:
        return not folder.is_symlink() and _hash(_entries(sorted(folder.iterdir()))) == wanted
    except (OSError, RuntimeError):
        return False


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    elif path.is_symlink() or path.exists():
        path.unlink()


def _copy(bundle: Bundle, to: Path) -> None:
    to.mkdir()
    for name, path, st in _entries(list(bundle.roots)):  # a folder sorts before what is in it
        target = to / name
        if stat.S_ISDIR(st.st_mode):
            target.mkdir(mode=0o755)
        elif stat.S_ISLNK(st.st_mode):
            target.symlink_to(os.readlink(path))
        else:
            shutil.copyfile(path, target, follow_symlinks=False)
            target.chmod(0o755 if st.st_mode & stat.S_IXUSR else 0o644)  # the same for everybody in the image


def provide(folder: Path, wanted: list[str], bundles: dict[str, Bundle]) -> None:
    """Every copy in `wanted` is in `folder`, exactly as approved: it is there, or it is made from `bundles`."""
    for key in wanted:
        if _is(folder / key, key):
            continue
        bundle = next((b for b in bundles.values() if b.hash == key), None)
        if bundle is None:
            raise RuntimeError("the approved copy of a project tool's files is gone or was changed: "
                               "run `koi run image --for-project` again")
        if folder.is_symlink():
            folder.unlink()
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)  # a copy may be easier to read than its original
        new = folder / f"{key}.new"
        _remove(new)
        _copy(bundle, new)
        if not _is(new, key):
            _remove(new)
            raise RuntimeError("the files of a project tool changed after you were asked: run the command again")
        _remove(folder / key)
        new.rename(folder / key)


def tidy(folder: Path, wanted: list[str]) -> None:
    """Remove the copies no Dockerfile uses any more. kAI can write here: never follow a link, never delete other names."""
    if folder.is_symlink():
        return
    try:
        for path in folder.iterdir():
            if _OURS.fullmatch(path.name) and path.name not in wanted:
                _remove(path)
        if not wanted:
            folder.rmdir()
    except OSError:  # nothing there, or not ours to remove: an old copy does no harm
        pass
