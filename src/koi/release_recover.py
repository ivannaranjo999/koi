"""A release that was cut off while it was published: its record, and what git says became of it.

The tag has to exist in the host repo before the push, so a kill between the two leaves a tag nobody published. The
record `release_publishing` is saved before that tag and cleared after the bookkeeping. Whoever holds the release lock
and finds a record looks at a leftover. No Engine: `ReleaseMixin._settle_publishing` acts on the answers.

Record: `tag`, `commit`, `object` (the tag object: a tag somebody made or moved has another one), `remote` (or None),
`branches` (the release branch first), and for the bookkeeping `included`, `tickets`, `told` or `hotfix`, and `still`
(old test failures it was published with).
Every function raises GitError when git cannot tell; the record then stays and nothing is changed.
"""
from __future__ import annotations

import json
from pathlib import Path

from koi import gitcore, gitmerge, gitops, gitremote
from koi.store import Store

KEY = "release_publishing"


def load(store: Store) -> dict | None:
    try:
        rec = json.loads(store.get(KEY) or "null")
    except ValueError:
        return None
    return rec if isinstance(rec, dict) and rec.get("tag") and rec.get("object") and rec.get("branches") else None


def save(store: Store, rec: dict) -> None:
    store.set(KEY, json.dumps(rec))


def publish_ref(tag: str) -> str:
    return f"refs/koi/publish/{tag}"  # per tag: never shared with another publish


def clear(store: Store, repo: Path, rec: dict) -> None:
    gitops.git("update-ref", "-d", publish_ref(rec["tag"]), cwd=repo, check=False)
    store.set(KEY, None)


def _value(repo: Path, ref: str) -> str:
    """What a ref points at, "" without that ref (unlike `ref_exists`, a git failure raises)."""
    return gitops.git("for-each-ref", "--format=%(objectname)", ref, cwd=repo)


def published(repo: Path, rec: dict) -> bool:
    """With a remote: it has this very tag (the push is all or nothing). Without: the tag is here and the release branch
    contains the commit."""
    ref = f"refs/tags/{rec['tag']}"
    if rec.get("remote"):
        out = gitops.git("ls-remote", "--tags", rec["remote"], ref, cwd=repo)
        return any(line.split() == [rec["object"], ref] for line in out.splitlines())
    if _value(repo, ref) != rec["object"]:  # the tag comes first, so without it no branch moved
        return False
    tip = _value(repo, f"refs/heads/{rec['branches'][0]}")
    return bool(tip) and rec["commit"] in gitops.git("rev-list", tip, cwd=repo).split()


def complete(repo: Path, rec: dict) -> str:
    """The git steps after a release is out; safe to repeat, never forced. Returns what did not work ("" = all did): the
    release stands all the same, and the next one merges the release branch into the work branch."""
    try:
        if rec.get("remote"):
            gitremote.fetch_remote(repo, rec["remote"])
            for b in rec["branches"]:
                gitmerge.fast_forward_checkout(repo, rec["remote"], b)
        else:
            for b in rec["branches"][1:]:
                gitmerge.advance_local_branch(repo, b, rec["commit"])
    except gitcore.GitError as e:
        return str(e)
    return ""


def withdraw(repo: Path, rec: dict) -> None:
    """Delete the tag of an unpublished release, only while it is still the one koi made."""
    ref = f"refs/tags/{rec['tag']}"
    if _value(repo, ref) == rec["object"]:
        gitops.git("update-ref", "-d", ref, rec["object"], cwd=repo)  # git checks the old value again


def take_back(store: Store, repo: Path, rec: dict) -> bool:
    """After an error while publishing. False: the release is out all the same (e.g. only the answer to the push was
    lost). True: it is taken back, or git cannot tell now and the record stays for later."""
    try:
        if published(repo, rec):
            return False
        withdraw(repo, rec)
        clear(store, repo, rec)
    except gitcore.GitError:
        pass
    return True
