"""A run's transcript on disk: `out/stream.jsonl`, or `stream.jsonl.gz` once `koi.run_folders` compressed it.

Callers always name the plain path; every reader of finished runs goes through here."""
from __future__ import annotations

import gzip
import os
import shutil
import zlib
from pathlib import Path


def packed(path: Path) -> Path:
    return path.with_name(path.name + ".gz")


def read_bytes(path: Path) -> bytes:
    """The whole transcript, compressed or not. OSError when there is none or it cannot be read."""
    try:
        return path.read_bytes()
    except FileNotFoundError:
        try:
            with gzip.open(packed(path), "rb") as f:
                return f.read()
        except (EOFError, zlib.error) as e:
            raise OSError(f"{packed(path)} is damaged: {e}") from e


def lines(path: Path) -> list[str]:
    return read_bytes(path).decode(errors="replace").splitlines()


def tail(path: Path, size: int) -> bytes:
    """The last `size` bytes; of a plain file only those are read."""
    try:
        with path.open("rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - size))
            return f.read()
    except FileNotFoundError:
        return read_bytes(path)[-size:]


def missing(path: Path) -> str:
    """Why an ended run has no transcript to show."""
    if path.parent.parent.is_dir():
        return "This run left no transcript."
    return "The files of this run are gone: koi deletes old run folders (setting runs.keep_days)."


def compress(path: Path, target: Path) -> None:
    """Write `path` compressed to `target`, which appears only when it is complete. `path` stays."""
    tmp = target.with_name(target.name + ".tmp")
    tmp.unlink(missing_ok=True)  # left by a koi that was killed
    try:
        with path.open("rb") as src, tmp.open("xb") as raw:
            with gzip.GzipFile(filename="", fileobj=raw, mode="wb") as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
            raw.flush()
            os.fsync(raw.fileno())
        shutil.copystat(path, tmp)
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def pack(path: Path) -> bool:
    """Compress the transcript of an ended run. The plain file goes only when the compressed one is complete, so a
    reader always finds one of them. Agents can write to this folder: links are never followed. False: nothing to do."""
    if path.parent.is_symlink() or path.is_symlink() or not path.is_file():
        return False
    compress(path, packed(path))
    path.unlink()
    return True
