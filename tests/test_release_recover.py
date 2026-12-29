"""A release that koi's death cut off while it was published (T-518). `Killed` stands for a kill or a power cut: no
`except GitError` sees it, so what it leaves is what a dead process leaves."""

import json
import subprocess
import sys

import pytest

from koi import gitcore, gitmerge, gitops, gitremote, release_recover
from koi.notify import Notifier
from koi.release import ReleaseLock

from conftest import git
import engine_helpers
from engine_helpers import happy_agent, run_until_quiet
from test_autonomy import _with_remote
from test_hotfix_lane import _released
from test_release import _commit
from test_release_lock import _dead_pid, _write


class Killed(BaseException):
    pass


def make_engine(cfg, script):
    e = engine_helpers.make_engine(cfg, script)
    e.notify = Notifier(e.store, echo=False)  # the event log of the real thing; no token, so it sends nothing
    return e


def setup(cfg, tmp_path, remote: bool, split: bool):
    """One finished ticket (T-1) on the work branch; returns the engine and the repository that must get the release."""
    _commit(cfg.repo, {"CHANGELOG.md": "# Changelog\n\n## Unreleased\n"}, "base")
    where = _with_remote(cfg, tmp_path) if remote else cfg.repo
    if split:
        cfg.git.work_branch = "dev"
        git("checkout", "-q", "-b", "dev", cwd=cfg.repo)
    _commit(cfg.repo, {"CHANGELOG.md": "# Changelog\n\n## Unreleased\n\n- Fix f\n", "f.py": "x\n"}, "T-1: f")
    if remote:
        git("push", "-q", "origin", cfg.git.work_branch, cwd=cfg.repo)
    if split:
        git("checkout", "-q", *(["main"] if remote else ["--detach"]), cwd=cfg.repo)
    e = make_engine(cfg, happy_agent)
    e.board.create("f", status="done")
    e.store.set("unreleased_tickets", json.dumps(["T-1"]))
    return e, where


def kill_at(mp, name: str, when, after: bool = False):
    """Die at the first call of the git step `name` whose arguments `when` accepts, before or `after` it did its work."""
    module = next(m for m in (gitops, gitmerge, gitremote) if hasattr(m, name))
    real = getattr(module, name)

    def dying(*a, **k):
        if when(*a):
            if after:
                real(*a, **k)
            raise Killed
        return real(*a, **k)
    mp.setattr(module, name, dying)


def die(e, name, when=lambda *a: True, after=False):
    with pytest.MonkeyPatch.context() as mp:
        kill_at(mp, name, when, after)
        with pytest.raises(Killed):
            e.release()
    _write(e.cfg.release_lock_path, pid=_dead_pid())  # `with` freed it; a dead process leaves it
    assert release_recover.load(e.store)


def pushing(*a):
    return a[0] == "push"


def tags(repo):
    return git("tag", "--list", cwd=repo).split()


def told(e, kind="release"):
    return [ev["message"] for ev in e.store.events(100) if ev["kind"] == kind]


def prod(cfg, e, out):
    """An environment that deploys releases, set up before the release that dies."""
    from koi import deploy_config
    cfg.deploy = deploy_config.parse({"prod": {"run": f"echo $KOI_TAG >> {out}", "after": "release"}})
    e.deploy_tick()


def deployed(e):
    from koi import deploys
    return deploys.load(e.store, "prod").get("tag")


SHAPES = pytest.mark.parametrize("remote,split", [(True, True), (True, False), (False, True), (False, False)])


# ------------------------------------------------------------------ before it was published
@SHAPES
def test_killed_before_publishing_is_taken_back_and_released_again(cfg, tmp_path, remote, split):
    e, where = setup(cfg, tmp_path, remote, split)
    prod(cfg, e, tmp_path / "out")
    die(e, "git" if remote else "advance_local_branch", pushing if remote else lambda *a: True)
    assert tags(cfg.repo) == ["v0.1.0"]  # the tag nobody published
    e = make_engine(cfg, happy_agent)  # the next start
    e.deploy_tick()
    assert not deployed(e) and tags(cfg.repo) == [] and release_recover.load(e.store) is None
    assert git("for-each-ref", "refs/koi/publish", cwd=cfg.repo) == ""
    assert not told(e) and e._unreleased_ids() == ["T-1"]
    assert e.release_text() == "released v0.1.0"  # the same work, the same version
    assert tags(where) == ["v0.1.0"] and "- Fix f" in git("show", "v0.1.0:CHANGELOG.md", cwd=where)
    assert len(told(e)) == 1 and "T-1" in told(e)[0]
    e.deploy_tick()
    assert deployed(e) == "v0.1.0"


def test_killed_before_the_tag_came_here(cfg, tmp_path):
    e, _ = setup(cfg, tmp_path, False, True)
    die(e, "git", lambda *a: a[0] == "fetch" and "refs/tags/v0.1.0:refs/tags/v0.1.0" in a)
    assert tags(cfg.repo) == []
    assert e.release_text() == "released v0.1.0" and len(told(e)) == 1


def test_a_project_without_a_release_commit(cfg):
    """The tagged commit was on the branch all along: only the tag says whether it was released."""
    e = make_engine(cfg, happy_agent)
    die(e, "git", lambda *a: a[0] == "fetch" and "refs/tags/v0.1.0:refs/tags/v0.1.0" in a)
    assert e.settle_release() and not told(e)
    assert e.release_text() == "released v0.1.0"


# ------------------------------------------------------------------ after it was published
@SHAPES
def test_killed_after_publishing_is_finished_once(cfg, tmp_path, remote, split):
    e, where = setup(cfg, tmp_path, remote, split)
    prod(cfg, e, tmp_path / "out")
    e.store.set("release_failed_at", "2026-01-01T00:00:00+00:00")
    die(e, "git" if remote else "advance_local_branch", pushing if remote else lambda *a: True, after=True)
    assert not told(e)
    e = make_engine(cfg, happy_agent)
    for _ in range(3):
        e.auto_release()
        e.deploy_tick()
    assert len(told(e)) == 1 and "v0.1.0" in told(e)[0] and "T-1" in told(e)[0]
    assert e._unreleased_ids() == [] and e.store.get("release_failed_at") is None
    assert tags(where) == tags(cfg.repo) == ["v0.1.0"] and deployed(e) == "v0.1.0"
    released = git("rev-parse", "v0.1.0^{commit}", cwd=where)
    assert {git("rev-parse", b, cwd=where) for b in ("main", cfg.git.work_branch)} == {released}  # both branches
    assert e.release_text().startswith("release failed: nothing to release")


def test_killed_after_telling_does_not_tell_again(cfg, tmp_path, monkeypatch):
    e, _ = setup(cfg, tmp_path, True, True)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(release_recover, "clear", lambda *a: (_ for _ in ()).throw(Killed()))
        with pytest.raises(Killed):
            e.release()
    assert len(told(e)) == 1
    e = make_engine(cfg, happy_agent)
    assert e.settle_release() and release_recover.load(e.store) is None
    assert len(told(e)) == 1


def test_koi_release_finishes_it_and_says_so(cfg, tmp_path):
    e, _ = setup(cfg, tmp_path, True, True)
    die(e, "git", pushing, after=True)
    assert e.release_text() == "released v0.1.0" and len(told(e)) == 1


def test_recovery_restarts_koi_on_its_own_release(cfg, tmp_path):
    e, _ = setup(cfg, tmp_path, True, True)
    cfg.git.self_update = True
    git("checkout", "-q", "main", cwd=cfg.repo)
    die(e, "git", pushing, after=True)
    assert not e.self_updated
    assert e.settle_release() and e.self_updated


def test_a_work_branch_that_moved_on_is_not_forced(cfg, tmp_path):
    e, _ = setup(cfg, tmp_path, False, True)
    die(e, "advance_local_branch", after=True)  # main moved, dev did not
    git("checkout", "-q", "dev", cwd=cfg.repo)
    _commit(cfg.repo, {"CHANGELOG.md": "# Changelog\n\n## Unreleased\n\n- Fix f\n- Fix g\n", "g.py": "g\n"}, "T-2: g")
    mine = git("rev-parse", "HEAD", cwd=cfg.repo)
    git("checkout", "-q", "--detach", cwd=cfg.repo)
    assert e.settle_release() and len(told(e)) == 1
    assert git("rev-parse", "dev", cwd=cfg.repo) == mine
    assert "did not follow" in told(e, "error")[0]


# ------------------------------------------------------------------ git cannot tell
def test_an_unreachable_remote_changes_nothing(cfg, tmp_path):
    e, where = setup(cfg, tmp_path, True, True)
    prod(cfg, e, tmp_path / "out")
    die(e, "git", pushing)
    where.rename(tmp_path / "away")
    e = make_engine(cfg, happy_agent)
    for _ in range(3):
        e.auto_release()
        e.deploy_tick()
    assert tags(cfg.repo) == ["v0.1.0"] and not deployed(e) and release_recover.load(e.store)
    assert len(told(e, "release_unsettled")) == 1
    assert "cannot tell yet" in e.release_text()
    (tmp_path / "away").rename(where)
    e._settle_failed_at = None  # `remote_sync_minutes` later
    assert e.settle_release() and tags(cfg.repo) == []


def test_a_lost_answer_to_the_push_is_a_release(cfg, tmp_path, monkeypatch):
    e, where = setup(cfg, tmp_path, True, True)
    real = gitops.git

    def lost(*a, **k):
        out = real(*a, **k)
        if pushing(*a):
            raise gitcore.GitError("connection reset")
        return out
    monkeypatch.setattr(gitops, "git", lost)
    assert e.release_text() == "released v0.1.0"
    assert tags(where) == tags(cfg.repo) == ["v0.1.0"] and release_recover.load(e.store) is None


def test_a_refused_push_leaves_no_record(cfg, tmp_path):
    e, where = setup(cfg, tmp_path, True, True)
    hook = where / "hooks" / "pre-receive"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    assert e.release_text().startswith("release failed")
    assert tags(cfg.repo) == [] and release_recover.load(e.store) is None


# ------------------------------------------------------------------ a person's tags, another process
@pytest.mark.parametrize("remote", [True, False])
def test_a_tag_of_a_person_stays(cfg, tmp_path, remote):
    e, _ = setup(cfg, tmp_path, remote, True)
    die(e, "git" if remote else "advance_local_branch", pushing if remote else lambda *a: True)
    git("tag", "-f", "v0.1.0", "main", cwd=cfg.repo)  # moved
    git("tag", "v0.0.9", "main", cwd=cfg.repo)  # made
    before = git("show-ref", "--tags", cwd=cfg.repo)
    assert e.settle_release() and release_recover.load(e.store) is None
    assert git("show-ref", "--tags", cwd=cfg.repo) == before


def test_a_release_in_another_process_is_left_alone(cfg, tmp_path):
    e, _ = setup(cfg, tmp_path, True, True)
    prod(cfg, e, tmp_path / "out")
    die(e, "git", pushing)
    rec = e.store.get(release_recover.KEY)
    other = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    try:
        _write(cfg.release_lock_path, pid=other.pid)
        e.auto_release()
        e.deploy_tick()
        assert not e.settle_release(now=True)
        assert tags(cfg.repo) == ["v0.1.0"] and e.store.get(release_recover.KEY) == rec and not deployed(e)
    finally:
        other.communicate(b"\n")
    assert e.settle_release() and tags(cfg.repo) == []


def test_the_lock_is_held_until_the_bookkeeping_is_done(cfg, tmp_path, monkeypatch):
    e, _ = setup(cfg, tmp_path, True, True)
    busy = []
    monkeypatch.setattr(e, "notify", lambda *a, **k: busy.append(ReleaseLock(cfg.release_lock_path, "x", 60).busy()))
    e.release()
    assert busy == [True]


# ------------------------------------------------------------------ the hotfix lane publishes the same way
@pytest.mark.parametrize("after", [False, True])
def test_a_hotfix_that_was_cut_off(cfg, tmp_path, after):
    remote, _ = _released(cfg, tmp_path)
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Fix crash", hotfix=True)
    with pytest.MonkeyPatch.context() as mp:
        kill_at(mp, "git", lambda *a: a[0] == "push" and "refs/tags/v0.1.1" in a, after)
        with pytest.raises(Killed):
            run_until_quiet(e, 40)
    assert release_recover.load(e.store)["hotfix"] == t.id and "v0.1.1" in tags(cfg.repo)
    e = make_engine(cfg, happy_agent)
    run_until_quiet(e, 40)
    done = e.board.get(t.id)
    assert done.status == "done" and done.meta["released"] == "v0.1.1"
    assert "v0.1.1" in tags(remote) and release_recover.load(e.store) is None
    assert sum("hotfix released as v0.1.1" in m for m in told(e)) == 1
    git("fetch", "-q", "origin", cwd=cfg.repo)
    git("merge-base", "--is-ancestor", "v0.1.1", "origin/dev", cwd=cfg.repo)
