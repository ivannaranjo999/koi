"""T-541: branches of finished tickets: what goes, what stays, what `koi doctor` lists. (T-146 had a first version.)"""
import datetime as dt
import shlex
import shutil
import subprocess

import pytest
from conftest import git
from test_engine import happy_agent, make_engine
from test_integrate_early import _branch, _setup

from koi import finished_branches as fb, gitclean, gitcore, home_cleanup, paths

LATER = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)


def merged(cfg, name, push=False):
    """A branch with one commit that main has too; its commit."""
    git("checkout", "-q", "-b", name, "main", cwd=cfg.repo)
    (cfg.repo / f"{name.replace('/', '_')}.txt").write_text("x\n")
    git("add", ".", cwd=cfg.repo)
    git("commit", "-qm", f"{name} work", cwd=cfg.repo)
    git("checkout", "-q", "main", cwd=cfg.repo)
    git("merge", "-q", "--ff-only", name, cwd=cfg.repo)
    if push:
        git("push", "-q", "origin", "main", name, cwd=cfg.repo)
    return git("rev-parse", name, cwd=cfg.repo)


def heads(repo):
    return set(git("for-each-ref", "--format=%(refname:short)", "refs/heads", cwd=repo).split())


@pytest.fixture
def bare(cfg, tmp_path):
    return _setup(cfg, tmp_path)


@pytest.fixture
def engine(cfg, bare):
    cfg.runner.kind = "local"
    return make_engine(cfg, happy_agent)


def add(engine, status, name=None, **meta):
    """A ticket and the name of its branch `koi/T-n-x`."""
    t = engine.board.create("x", status=status, **meta)
    return t, name or f"koi/{t.id}-x"


def events(engine):
    return [e["message"] for e in engine.store.events(50, (fb.EVENT,))]


def test_only_merged_branches_of_finished_tickets_go(cfg, engine):
    gone, stay = [], ["main", "koi/dev", "feature/foo", "koi/T-99-no-ticket"]
    for status in ("done", "dropped", "split"):
        gone.append((add(engine, status)[1]))
    for status in ("backlog", "paused", "review", "needs_human"):
        stay.append(add(engine, status)[1])
    shas = {b: merged(cfg, b) for b in gone + stay[2:]}
    git("branch", "koi/dev", "main", cwd=cfg.repo)
    unmerged = add(engine, "done")[1]
    _branch(cfg, unmerged, {2: "only here"})
    stay.append(unmerged)
    assert fb.clean(cfg, LATER) == ["3 merged branches of T-1, T-2, T-3 removed"]
    assert heads(cfg.repo) == set(stay)
    (line,) = events(engine)
    assert all(f"{b} {shas[b][:12]}" in line for b in gone) and "git branch NAME COMMIT" in line
    git("branch", gone[0], shas[gone[0]][:12], cwd=cfg.repo)  # what the line promises
    assert fb.clean(cfg, LATER) == ["1 merged branch of T-1 removed"]
    assert fb.clean(cfg, LATER) == [] and len(events(engine)) == 2


def test_a_squash_commit_that_names_the_ticket_is_no_proof(cfg, engine):
    _, b = add(engine, "done")
    _branch(cfg, b, {2: "only here"})
    git("commit", "-q", "--allow-empty", "-m", "T-1: squashed", cwd=cfg.repo)
    assert fb.clean(cfg, LATER) == [] and b in heads(cfg.repo)


def test_release_branch_counts_too(cfg, engine):
    cfg.git.work_branch, cfg.git.release_branch = "koi/dev", "main"
    git("branch", "koi/dev", "main", cwd=cfg.repo)
    _, b = add(engine, "done")
    merged(cfg, b)
    assert fb.clean(cfg, LATER) == ["1 merged branch of T-1 removed"]


def test_checked_out_running_and_shared_branches_stay(cfg, engine, tmp_path):
    names = [add(engine, "done")[1] for _ in range(4)]
    for b in names:
        merged(cfg, b, push=True)
        fb.note_pushed(engine.store, b)
    git("checkout", "-q", names[0], cwd=cfg.repo)
    git("worktree", "add", "-q", str(tmp_path / "wt"), names[1], cwd=cfg.repo)
    engine.store.add_run("T-3", "tester", "haiku")
    add(engine, "review", branch=names[3])
    assert fb.clean(cfg, LATER) == []
    assert set(names) <= heads(cfg.repo) and set(names) <= heads(tmp_path / "remote.git")


def test_a_broken_ticket_file_keeps_its_branch(cfg, engine):
    t, b = add(engine, "done")
    merged(cfg, b)
    t.path.write_text("---\nid: [\n---\n")
    assert fb.clean(cfg, LATER) == [] and b in heads(cfg.repo)


# ------------------------------------------------------------------ the remote
def test_remote_branch_goes_only_when_koi_pushed_it(cfg, engine, bare):
    names = [add(engine, "done")[1] for _ in range(4)]
    for b in names:
        merged(cfg, b, push=True)
    fb.note_pushed(engine.store, names[0])
    engine.store.event("ready_to_merge", f"ready: https://github.com/a/b/compare/main...{names[1]}?expand=1", "T-2")
    engine.board.update("T-3", branch=names[2], pr="https://github.com/a/b/pull/1")
    git("branch", "-q", "-D", names[0], cwd=cfg.repo)  # only the remote copy is left
    assert fb.clean(cfg, LATER) == ["6 merged branches of T-2, T-3, T-4, T-1 removed"]
    assert heads(bare) == {"main", names[3]} and heads(cfg.repo) == {"main"}
    assert f"origin/{names[0]} " in events(engine)[0]


def test_no_remote_delete_without_push_and_no_branch_delete_when_switched_off(cfg, engine, bare):
    _, b = add(engine, "done")
    merged(cfg, b, push=True)
    fb.note_pushed(engine.store, b)
    cfg.git.delete_merged_branch = False
    assert fb.clean(cfg, LATER) == []
    cfg.git.delete_merged_branch, cfg.git.push = True, False
    assert fb.clean(cfg, LATER) == ["1 merged branch of T-1 removed"] and b in heads(bare)


def test_remote_branch_somebody_pushed_to_since_stays(cfg, engine, bare, tmp_path):
    _, b = add(engine, "done")
    merged(cfg, b, push=True)
    fb.note_pushed(engine.store, b)
    other = tmp_path / "other"
    git("clone", "-q", "-b", b, str(bare), str(other), cwd=tmp_path)
    git("-c", "user.name=a", "-c", "user.email=a@b", "commit", "-q", "--allow-empty", "-m", "new", cwd=other)
    git("push", "-q", "origin", b, cwd=other)
    done, failed = fb.clean(cfg, LATER)
    assert done == "1 merged branch of T-1 removed" and failed.startswith(f"could not remove origin/{b}: ")
    assert b in heads(bare)


def test_engine_notes_its_pushes(cfg, engine, bare):
    t, b = add(engine, "ready_to_merge", branch="koi/T-1-x")
    merged(cfg, b)
    assert not fb.pushed_by_koi(engine.store, t, b)
    engine._publish_one(t, [])
    assert b in heads(bare) and fb.pushed_by_koi(engine.store, t, b)


# ------------------------------------------------------------------ worktrees and the job
def test_only_koi_worktree_entries_without_folder_go(cfg, engine, tmp_path):
    root = paths.home() / "scratch"
    root.mkdir(parents=True)
    trees = {n: p for n, p in (("gone", root / "gone"), ("there", root / "there"), ("locked", root / "locked"),
                               ("theirs", tmp_path / "usb-disk"))}
    for p in trees.values():
        git("worktree", "add", "-q", "--detach", str(p), cwd=cfg.repo)
    git("worktree", "lock", str(trees["locked"]), cwd=cfg.repo)
    for n in ("gone", "locked", "theirs"):
        shutil.rmtree(trees[n])
    assert fb.clean(cfg, LATER) == ["1 stale worktree entry removed"]
    listed = git("worktree", "list", cwd=cfg.repo)
    assert str(trees["gone"]) not in listed and all(str(trees[n]) in listed for n in ("there", "locked", "theirs"))


def test_job_runs_it_and_one_failure_does_not_stop_the_rest(cfg, engine, monkeypatch):
    names = [add(engine, "done")[1] for _ in range(2)]
    for b in names:
        merged(cfg, b)
    real = gitclean.delete

    def refuse(repo, b):
        if b.name == names[0]:
            raise gitcore.GitError("nope")
        real(repo, b)
    monkeypatch.setattr(gitclean, "delete", refuse)
    assert home_cleanup.job(cfg, LATER) == f"1 merged branch of T-2 removed; could not remove {names[0]}: nope"
    monkeypatch.setattr(gitclean, "delete", real)
    assert fb.clean(cfg, dt.datetime.now(dt.timezone.utc)) == []  # out of time
    assert home_cleanup.job(cfg, LATER) == "1 merged branch of T-1 removed"


def test_no_repository_is_no_error(cfg, engine):
    cfg.repo = cfg.repo / "missing"
    assert fb.clean(cfg, LATER) == [] == fb.doctor_lines(cfg)


# ------------------------------------------------------------------ koi doctor
def test_doctor_lists_unmerged_work_once_with_a_command_that_works(cfg, engine):
    assert fb.doctor_lines(cfg) == []
    _, b = add(engine, "done")
    _, paused = add(engine, "paused")
    _branch(cfg, b, {2: "only here"})
    _branch(cfg, paused, {3: "later"})
    git("push", "-q", "origin", b, cwd=cfg.repo)  # the same commits on the remote are not listed again
    head, row, look = fb.doctor_lines(cfg)
    assert "not in main" in head and row == f"  T-1: 1 commit on {b}"
    out = subprocess.run(shlex.split(look), capture_output=True, text=True, check=True).stdout
    assert out.splitlines() == [out.strip()] and f"{b} work" in out
    git("branch", "-q", "-D", b, cwd=cfg.repo)
    assert fb.doctor_lines(cfg)[1] == f"  T-1: 1 commit on origin/{b}"
