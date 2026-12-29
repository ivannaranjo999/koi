"""`koi doctor` warnings about `data.remote`. Reads settings, state and file sizes only: it never runs a command."""
from __future__ import annotations

import re

from koi import mount_copy, remote_data
from koi.config import Config
from koi.doctor import Check
from koi.remote_data_config import RemoteData
from koi.remote_data_jobs import PREFIX
from koi.store import Store

_SSH = re.compile(r"(?<![\w./-])(?:/(?:usr/(?:local/)?)?bin/)?(?:ssh|scp|sftp)(?=\s)")
_BATCH = re.compile(r"BatchMode[\s=]+[\"']?yes\b", re.I)


def _warn(src: RemoteData, detail: str, fix: str) -> Check:
    return Check("remote data", False, f"{src.name}: {detail}", fix, required=False)


def may_ask(command: str) -> bool:
    """Is there an ssh, scp or sftp call without `BatchMode=yes` before the next one? The text only, so an option
    that comes from a variable or `~/.ssh/config` is not seen."""
    starts = [m.start() for m in _SSH.finditer(command)]
    return any(not _BATCH.search(command, at, end) for at, end in zip(starts, [*starts[1:], len(command)]))


def _check_source(cfg: Config, store: Store, src: RemoteData) -> list[Check]:
    state, out = remote_data.load(store, src.name), []
    failure = remote_data.failure(state)
    if failure:
        out.append(_warn(src, f"the last fetch failed: {failure.get('result') or 'no reason recorded'}",
                         f"fix the command with `koi config edit`, then `koi job run {PREFIX}{src.name}`"))
    if state.get("fetched") and remote_data.seconds_since(state["fetched"]) > 2 * src.every_hours * 3600:
        out.append(_warn(src, f"the copy is older than {2 * src.every_hours} h (every_hours is {src.every_hours})",
                         f"koi fetches only while it runs (`koi up`); see `koi describe job {PREFIX}{src.name}`"))
    if may_ask(src.run):
        out.append(_warn(src, "an ssh command without BatchMode=yes could wait for a password until the timeout",
                         "add `-o BatchMode=yes` to every ssh, scp and sftp in the command (docs/data.md)"))
    cap_mb = cfg.runner.mount_copy_max_mb
    if mount_copy._size_capped(remote_data.source_dir(cfg.name, src.name) / "current", cap_mb * 1024 * 1024) \
            > cap_mb * 1024 * 1024:
        out.append(_warn(src, f"the copy is over {cap_mb} MB: agents do not get it unless the disk supports "
                              "copy-on-write", "fetch less, or raise runner.mount_copy_max_mb"))
    return out


def check_remote_data(cfg: Config) -> list[Check]:
    """Warnings only; nothing when no source is configured."""
    if not cfg.remote_data:
        return []
    out: list[Check] = []
    store = Store(cfg.db_path)
    for src in cfg.remote_data.values():
        try:
            out += _check_source(cfg, store, src)
        except Exception as e:  # noqa: BLE001  doctor must not crash on one source
            out.append(_warn(src, f"could not be checked ({type(e).__name__})", f"see `koi describe job {PREFIX}{src.name}`"))
    return out
