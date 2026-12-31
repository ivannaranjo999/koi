"""An existing project keeps its branches: tickets start from its own branch and end as a pull request or a ready branch,
koi releases nothing by itself, and every way to merge a pull request ends the ticket."""
import os
import subprocess
import urllib.error

import pytest

from conftest import git
from koi import cli, config as config_mod, detect, doctor, gitmerge, gitremote, gitworkspace, needs, ops, project_kind, wizard
from koi.doctor import Check
from koi.notify import Notifier
from test_engine import happy_agent, make_engine, run_until_quiet
from test_project_kind import make


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(doctor, "run_checks", lambda cfg: [Check("repo", True, "x")])
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)


def commit(repo, name, text, message):
    (repo / name).write_text(text)
    git("add", "-A", cwd=repo)
    git("commit", "-q", "-m", message, cwd=repo)


def cloned(tmp_path, branch="trunk"):
    """An old project on `branch`, as its owner's clone of a bare remote."""
    seed = make(tmp_path / "seed", days=400)
    git("branch", "-m", "main", branch, cwd=seed)
    git("clone", "-q", "--bare", str(seed), str(tmp_path / "remote.git"), cwd=tmp_path)
    repo = tmp_path / "shop"
    git("clone", "-q", str(tmp_path / "remote.git"), str(repo), cwd=tmp_path)
    git("config", "user.name", "t", cwd=repo)
    git("config", "user.email", "t@t", cwd=repo)
    return repo, tmp_path / "remote.git"


def refs(repo):
    return git("for-each-ref", "--format=%(refname) %(objectname)", cwd=repo)


def init(repo, *flags):
    assert cli.main(["init", str(repo), "--yes", *flags]) == 0
    cfg = config_mod.load(repo.name)
    cfg.runner.kind = "local"
    cfg.sweep.enabled = False
    cfg.jobs.disabled = ["tool_update", "image_refresh", "run_cleanup", "home_cleanup", "backup"]  # as in conftest
    return cfg


def ready(cfg, real_events=False):
    """An engine with one finished ticket, and its branch. `real_events`: the event log as `koi up` writes it."""
    e = make_engine(cfg, happy_agent)
    if real_events:
        e.notify = Notifier(e.store, echo=False)
    t = e.board.create("Round the prices")
    run_until_quiet(e)
    t = e.board.get(t.id)
    assert t.status == "ready_to_merge", t.text()
    return e, t.id, t.meta["branch"]


def notices(e):
    return "\n".join(r["message"] for r in e.store.events(200, ["notice"]))


# ------------------------------------------------------------------ setup
def test_setup_and_the_first_tick_change_no_branch(tmp_path, capsys):
    repo, remote = cloned(tmp_path)
    git("branch", "master", cwd=repo)
    before = refs(repo), refs(remote)
    cfg = init(repo)
    g = cfg.git
    assert (g.work_branch, g.release_branch, g.release, g.auto_merge, g.open_pr) == ("trunk", "trunk", "manual", False, True)
    assert ("branches from trunk, leaves finished branches for you to merge, you release\n"
            "  To change it: `koi -p shop edit config`, the part `git:`\n") in capsys.readouterr().out
    e = make_engine(cfg, happy_agent)
    e.tick()
    assert (refs(repo), refs(remote)) == before


def test_the_line_and_the_next_step_of_a_github_project(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    repo, _ = cloned(tmp_path)
    git("remote", "set-url", "origin", "git@github.com:o/shop.git", cwd=repo)
    init(repo)
    out = capsys.readouterr().out
    assert "branches from trunk, opens pull requests, you release" in out
    assert "koi set config GITHUB_TOKEN -p shop" in out


def test_a_person_may_still_ask_for_more(tmp_path, capsys):
    repo, _ = cloned(tmp_path)
    git("branch", "next", cwd=repo)
    cfg = init(repo, "--auto-merge", "--branch", "next")
    assert cfg.git.auto_merge and cfg.git.work_branch == cfg.git.release_branch == "next"
    assert "merges by itself after review and tests, you release" in capsys.readouterr().out


def test_other_projects_keep_koi_dev_and_their_releases(tmp_path):
    cfg = init(make(tmp_path / "young"))
    assert (cfg.git.work_branch, cfg.git.release_branch, cfg.git.release) == ("koi/dev", "main", "auto")
    old = init(make(tmp_path / "old", days=400), "--changes", "normal")
    assert (old.git.work_branch, old.git.release) == ("koi/dev", "auto")


def test_the_question_names_the_projects_own_branch(tmp_path, monkeypatch):
    repo, _ = cloned(tmp_path)
    asked = []
    monkeypatch.setattr("koi.prompt.interactive", lambda args: True)
    monkeypatch.setattr("koi.first_tool.resolve", lambda args, interactive: ("claude", None))
    monkeypatch.setattr("builtins.input", lambda p: asked.append(p) or "")
    assert cli.main(["create", "project", "--repo", str(repo)]) == 0
    question = next(p for p in asked if "ranch" in p)
    assert "[trunk]" in question and "dev branch" not in question


# ------------------------------------------------------------------ the project's own branch
def test_the_default_branch_of_the_remote_wins(tmp_path):
    repo, _ = cloned(tmp_path)
    git("branch", "master", cwd=repo)
    git("checkout", "-q", "-b", "feature", cwd=repo)
    assert detect.own_branches(repo) == ("trunk", None)
    assert detect.detect_branch(repo) == "master"  # other projects: as before
    git("update-ref", "refs/remotes/origin/main", "trunk", cwd=repo)
    git("update-ref", "-d", "refs/remotes/origin/trunk", cwd=repo)  # origin/HEAD points to nothing
    assert detect.own_branches(repo) == ("main", None)


def test_a_remote_without_a_known_default_branch(tmp_path):
    repo, _ = cloned(tmp_path)
    git("branch", "master", cwd=repo)
    git("remote", "set-head", "origin", "--delete", cwd=repo)
    assert detect.own_branches(repo) == ("trunk", None)


def test_without_a_remote_the_checked_out_branch_wins(tmp_path):
    repo = make(tmp_path / "shop", days=400)
    git("branch", "-m", "main", "master", cwd=repo)
    git("checkout", "-q", "-b", "trunk", cwd=repo)
    commit(repo, "b.py", "b\n", "trunk went on")
    assert detect.own_branches(repo) == ("trunk", None)
    before = refs(repo)
    cfg = init(repo)
    assert (cfg.git.work_branch, cfg.git.release_branch) == ("trunk", "trunk")
    make_engine(cfg, happy_agent).tick()
    assert refs(repo) == before
    git("checkout", "-q", "--detach", cwd=repo)
    assert detect.own_branches(repo) == ("master", None)  # nothing checked out: the usual names


def test_without_a_remote_a_checked_out_dev_branch_is_not_the_default(tmp_path):
    repo = make(tmp_path / "shop", days=400)
    git("checkout", "-q", "-b", "dev", cwd=repo)
    assert detect.own_branches(repo) == ("main", "dev")
    git("branch", "-D", "main", cwd=repo)
    assert detect.own_branches(repo) == ("dev", None)


@pytest.mark.parametrize("name", ["dev", "develop"])
def test_a_dev_branch_in_use_stays_the_work_branch(tmp_path, name):
    repo, remote = cloned(tmp_path)
    git("push", "-q", "origin", f"trunk:{name}", cwd=repo)  # only on the remote, level with trunk
    before = refs(remote)
    cfg = init(repo)
    assert (cfg.git.work_branch, cfg.git.release_branch, cfg.git.release) == (name, "trunk", "manual")
    make_engine(cfg, happy_agent).tick()
    assert refs(remote) == before


def test_an_abandoned_or_private_dev_branch_is_not_used(tmp_path):
    repo, _ = cloned(tmp_path)
    git("branch", "dev", cwd=repo)
    assert detect.own_branches(repo) == ("trunk", None)  # never pushed: it is the owner's alone
    git("push", "-q", "origin", "dev", cwd=repo)
    assert detect.own_branches(repo) == ("trunk", "dev")
    commit(repo, "b.py", "b\n", "trunk went on")
    git("push", "-q", "origin", "trunk", cwd=repo)
    old = "2001-01-01T00:00:00 +0000"
    git("checkout", "-q", "dev", cwd=repo)
    subprocess.run(["git", "commit", "-q", "--amend", "--no-edit", "--date", old], cwd=repo, check=True,
                   env={**os.environ, "GIT_COMMITTER_DATE": old})
    git("push", "-q", "-f", "origin", "dev", cwd=repo)
    assert detect.own_branches(repo) == ("trunk", None)


# ------------------------------------------------------------------ the end of a ticket
def test_a_finished_ticket_opens_a_pull_request(tmp_path, monkeypatch):
    repo, remote = cloned(tmp_path)
    calls = []
    monkeypatch.setenv("GITHUB_TOKEN", "x")
    monkeypatch.setattr(gitremote, "github_slug", lambda *a: "o/shop")
    monkeypatch.setattr(gitremote, "open_pr", lambda *a: calls.append(a) or "https://github.com/o/shop/pull/7")
    trunk = git("rev-parse", "trunk", cwd=remote)
    e, tid, branch = ready(init(repo))
    (slug, _, base, head, title, body), = calls
    assert (slug, base, head, title) == ("o/shop", "trunk", branch, f"{tid}: Round the prices")
    assert "## What changed\n\nbuilt" in body and "reviewed" in body
    assert e.board.get(tid).meta["pr"].endswith("/pull/7") and f"refs/heads/{branch}" in refs(remote)
    assert git("rev-parse", "trunk", cwd=remote) == trunk and git("tag", cwd=remote) == git("tag", cwd=repo) == ""


def test_a_refused_pull_request_leaves_the_link(tmp_path, monkeypatch):
    repo, remote = cloned(tmp_path)
    monkeypatch.setenv("GITHUB_TOKEN", "x")
    monkeypatch.setattr(gitremote, "github_slug", lambda *a: "o/shop")

    def offline(*a, **k):
        raise urllib.error.URLError("no route")

    monkeypatch.setattr(gitremote.urllib.request, "urlopen", offline)
    e, tid, branch = ready(init(repo))
    said = notices(e)
    assert "could not open the pull request" in said and f"/compare/trunk...{branch}?expand=1" in said
    assert f"refs/heads/{branch}" in refs(remote)


def test_without_a_remote_the_branch_is_ready_and_the_next_step_is_said(tmp_path):
    repo = make(tmp_path / "shop", days=400)
    cfg = init(repo)
    e, tid, branch = ready(cfg)
    assert f"`git checkout main`, then `git merge {branch}`" in notices(e)
    assert sorted(git("branch", "--format=%(refname:short)", cwd=repo).split()) == sorted([branch, "main"])
    git("merge", "-q", branch, cwd=repo)
    e.sync_remote(force=True)
    assert e.board.get(tid).status == "done" and git("tag", cwd=repo) == ""


def test_a_release_by_hand_still_works(tmp_path):
    repo, remote = cloned(tmp_path)
    e, tid, branch = ready(init(repo))
    git("merge", "-q", branch, cwd=repo)
    git("push", "-q", "origin", "trunk", cwd=repo)
    e.sync_remote(force=True)
    run_until_quiet(e, 3)
    assert e.board.get(tid).status == "done" and git("tag", cwd=remote) == ""
    assert e.release() == "0.1.0"
    assert git("tag", cwd=remote) == "v0.1.0"
    assert git("for-each-ref", "--format=%(refname:short)", "refs/heads", cwd=remote).split() == [branch, "trunk"]


# ------------------------------------------------------------------ how the owner merges
def owner(tmp_path, remote):
    """Another clone, so koi's repository only learns of it by a fetch. The base went on meanwhile."""
    other = tmp_path / "owner"
    git("clone", "-q", str(remote), str(other), cwd=tmp_path)
    git("config", "user.name", "o", cwd=other)
    git("config", "user.email", "o@o", cwd=other)
    commit(other, "other.py", "o\n", "Something else")
    return other


def merge(other, how, branch):
    if how == "merge":
        git("merge", "-q", "--no-ff", "-m", "Merge pull request #7", f"origin/{branch}", cwd=other)
    elif how == "rebase":
        git("cherry-pick", f"trunk..origin/{branch}", cwd=other)
        git("commit", "-q", "--amend", "-m", "Prices, reworded", cwd=other)
    else:
        git("merge", "-q", "--squash", f"origin/{branch}", cwd=other)
        git("commit", "-q", "-m", how, cwd=other)


@pytest.mark.parametrize("later", ["", "same lines", "branch deleted"])
@pytest.mark.parametrize("how", ["merge", "rebase", "T-1: Round the prices (#7)", "Prices are rounded (#7)"])
def test_every_way_to_merge_ends_the_ticket(tmp_path, how, later):
    repo, remote = cloned(tmp_path)
    e, tid, branch = ready(init(repo))
    other = owner(tmp_path, remote)
    merge(other, how, branch)
    if later == "same lines":
        commit(other, "feature.py", "print('changed again')\n", "Go on")
    git("push", "-q", "origin", "trunk", *([f":{branch}"] if later == "branch deleted" else []), cwd=other)
    e.sync_remote(force=True)
    assert e.board.get(tid).status == "done"


def test_a_branch_that_is_not_merged_stays_open(tmp_path):
    repo, remote = cloned(tmp_path)
    commit(repo, "x.py", "1\n", "T-1 of our own tracker")  # an id koi will use again
    git("push", "-q", "origin", "trunk", cwd=repo)
    e, tid, branch = ready(init(repo))
    other = owner(tmp_path, remote)
    commit(other, "feature.py", "print('hi')\n", "Nearly the same")
    assert tid == "T-1" and not gitmerge.is_merged(repo, branch, "refs/remotes/origin/trunk", tid)
    git("push", "-q", "origin", "trunk", cwd=other)
    git("fetch", "-q", cwd=repo)
    assert not gitmerge.is_merged(repo, branch, "refs/remotes/origin/trunk", tid)
    git("branch", "empty", "origin/trunk", cwd=repo)
    git("checkout", "-q", "empty", cwd=repo)
    git("commit", "-q", "--allow-empty", "-m", "nothing", cwd=repo)
    assert not gitmerge.is_merged(repo, "empty", "refs/remotes/origin/trunk", "T-9")


def test_a_deleted_branch_koi_cannot_explain_waits_for_the_owner(tmp_path):
    repo, remote = cloned(tmp_path)
    cfg = init(repo)
    e, tid, branch = ready(cfg)
    e.board.update(tid, pr="https://github.com/o/shop/pull/7")
    git("update-ref", "-d", f"refs/heads/{branch}", cwd=remote)
    e.sync_remote(force=True)
    e.sync_remote(force=True)
    t = e.board.get(tid)
    assert t.status == "needs_human" and branch not in refs(remote)  # not pushed again behind the owner's back
    need = needs.hold(t, cfg, e.store)
    assert "/pull/7" in need.text and "status=done" in need.text and need.command == f"koi set {tid} status=done"
    ops.set_status(e.board, tid, "ready_to_merge", "moved")
    e.sync_remote(force=True)
    assert e.board.get(tid).status == "ready_to_merge" and branch in refs(remote)


def test_a_deleted_branch_from_before_the_push_note_is_not_pushed_again(tmp_path, monkeypatch):
    repo, remote = cloned(tmp_path)
    monkeypatch.setattr(gitremote, "github_slug", lambda *a: "o/shop")
    e, tid, branch = ready(init(repo), real_events=True)
    e.store.set(f"pushed_branch:{branch}", None)  # pushed by an older koi: only the compare link tells
    assert not e.board.get(tid).meta.get("pr")
    git("update-ref", "-d", f"refs/heads/{branch}", cwd=remote)
    e.sync_remote(force=True)
    assert e.board.get(tid).status == "needs_human" and branch not in refs(remote)
    ops.set_status(e.board, tid, "ready_to_merge", "moved")
    e.sync_remote(force=True)  # the owner wants it: the old link does not stop the ticket a second time
    assert e.board.get(tid).status == "ready_to_merge" and branch in refs(remote)
    git("update-ref", "-d", f"refs/heads/{branch}", cwd=remote)
    e.sync_remote(force=True)
    assert e.board.get(tid).status == "needs_human" and branch not in refs(remote)


def test_without_any_branch_an_old_commit_with_the_same_id_is_no_merge(tmp_path):
    repo, remote = cloned(tmp_path)
    commit(repo, "x.py", "1\n", "T-1: of our own tracker")
    git("push", "-q", "origin", "trunk", cwd=repo)
    cfg = init(repo)
    e, tid, branch = ready(cfg)
    git("update-ref", "-d", f"refs/heads/{branch}", cwd=repo)
    e.sync_remote(force=True)
    assert e.board.get(tid).status == "ready_to_merge"  # the copy of the remote still tells: not merged
    git("update-ref", "-d", f"refs/heads/{branch}", cwd=remote)
    e.sync_remote(force=True)
    t = e.board.get(tid)
    need = needs.hold(t, cfg, e.store)
    assert t.status == "needs_human" and f"koi set {tid} status=done" in need.text
    assert need.command == f"koi retry {tid} --to in_progress"


def test_a_merge_is_found_after_the_local_branch_was_deleted(tmp_path):
    repo, remote = cloned(tmp_path)
    e, tid, branch = ready(init(repo))
    other = owner(tmp_path, remote)
    merge(other, "Prices are rounded (#7)", branch)
    git("push", "-q", "origin", "trunk", cwd=other)
    git("update-ref", "-d", f"refs/heads/{branch}", cwd=repo)
    e.sync_remote(force=True)
    assert e.board.get(tid).status == "done"


def only_on_the_remote(tmp_path, **git_settings):
    """A finished ticket whose local branch was deleted; koi still has the copy of the remote."""
    repo, remote = cloned(tmp_path)
    cfg = init(repo)
    e, tid, branch = ready(cfg)
    for key, value in git_settings.items():
        setattr(cfg.git, key, value)
    git("update-ref", "-d", f"refs/heads/{branch}", cwd=repo)
    return repo, remote, e, tid, branch


def test_auto_merge_takes_the_copy_of_the_remote(tmp_path):
    repo, remote, e, tid, branch = only_on_the_remote(tmp_path, auto_merge=True)
    e.sync_remote(force=True)
    run_until_quiet(e)
    t = e.board.get(tid)
    assert t.status == "done" and "missing" not in t.text(), t.text()
    assert "print('hi')" in git("show", "trunk:feature.py", cwd=remote)


def test_a_hotfix_takes_the_copy_of_the_remote(tmp_path):
    repo, remote, e, tid, branch = only_on_the_remote(tmp_path, auto_merge=True, work_branch="dev")
    git("push", "-q", "origin", "trunk:dev", cwd=repo)
    git("branch", "dev", "trunk", cwd=repo)
    e.board.update(tid, hotfix=True)
    e.sync_remote(force=True)
    run_until_quiet(e)
    t = e.board.get(tid)
    assert t.status == "done", t.text()
    assert all("print('hi')" in git("show", f"{b}:feature.py", cwd=remote) for b in ("trunk", "dev"))


def test_a_solved_conflict_is_saved_with_the_copy_of_the_remote(tmp_path):
    repo, remote = cloned(tmp_path)
    e, tid, branch = ready(init(repo))
    other = owner(tmp_path, remote)
    commit(other, "feature.py", "print('theirs')\n", "Their feature")
    git("push", "-q", "origin", "trunk", cwd=other)
    git("update-ref", "-d", f"refs/heads/{branch}", cwd=repo)
    git("fetch", "-q", cwd=repo)
    ws, ref = tmp_path / "ws", f"refs/remotes/origin/{branch}"
    assert gitmerge.merges_cleanly(repo, ref, "refs/remotes/origin/trunk") is False
    gitworkspace.prepare_workspace(repo, ws, "refs/remotes/origin/trunk", None)
    git("fetch", "-q", str(repo), f"+{ref}:refs/heads/{branch}", cwd=ws)
    assert gitmerge.merge_keep_conflict(ws, branch, "m")[0] is False
    (ws / "feature.py").write_text("print('both')\n")
    git("add", "-A", cwd=ws)
    gitmerge.conclude_merge(ws)
    gitmerge.save_resolution(repo, ws, branch, ref, "origin")
    assert git("show", f"{branch}:feature.py", cwd=remote).strip() == "print('both')"
    assert git("rev-parse", branch, cwd=repo) == git("rev-parse", branch, cwd=remote)


def test_partners_and_the_pull_request_accept_the_copy_of_the_remote(tmp_path):
    repo, remote, e, tid, branch = only_on_the_remote(tmp_path)
    other = e.board.create("Partner")
    e.board.update(other.id, ships_with=[tid])
    assert e.ship_state(e.board.get(other.id))[1] == []
    e.publish(e.board.get(tid))
    assert "push failed" not in notices(e) and branch in refs(remote)


def test_an_agent_goes_on_from_the_copy_of_the_remote(tmp_path):
    repo, remote, e, tid, branch = only_on_the_remote(tmp_path)
    tip = git("rev-parse", f"refs/remotes/origin/{branch}", cwd=repo)
    ws = tmp_path / "ws"
    gitworkspace.prepare_workspace(repo, ws, "refs/remotes/origin/trunk", branch, remote="origin")
    assert git("rev-parse", "HEAD", cwd=ws) == tip
    assert e._head(e.board.get(tid)).strip() == tip.strip()


def test_a_refresh_starts_from_the_copy_of_the_remote(tmp_path):
    repo, remote, e, tid, branch = only_on_the_remote(tmp_path)
    owner(tmp_path, remote)
    git("push", "-q", "origin", "trunk", cwd=tmp_path / "owner")
    git("fetch", "-q", cwd=repo)
    status, sha = gitmerge.update_branch(repo, tmp_path / "ws", branch, "refs/remotes/origin/trunk", "m", "origin", "origin")
    assert status == "clean" and git("rev-parse", branch, cwd=remote).strip() == sha
    assert "print('hi')" in git("show", f"{branch}:feature.py", cwd=repo)


def test_a_push_that_never_worked_is_tried_again(tmp_path):
    repo, remote = cloned(tmp_path)
    cfg = init(repo)
    git("remote", "set-url", "origin", str(tmp_path / "nowhere"), cwd=repo)
    e, tid, branch = ready(cfg)
    git("remote", "set-url", "origin", str(remote), cwd=repo)
    e.sync_remote(force=True)
    assert e.board.get(tid).status == "ready_to_merge" and branch in refs(remote)


def test_the_hint_for_normal_starts_no_releases():
    assert not any(k.startswith("git.") for k in project_kind.settings(project_kind.SMALL))


@pytest.mark.parametrize("change, opens", [({}, True), ({"auto_merge": True}, False), ({"push": False}, False), ({"open_pr": False}, False)])
def test_setup_and_publishing_agree_on_pull_requests(tmp_path, monkeypatch, change, opens):
    """One setting changed: the setup line, the token step and what happens to a finished ticket say the same."""
    cfg = init(cloned(tmp_path)[0])
    calls = []
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(gitremote, "github_slug", lambda *a: "o/shop")
    monkeypatch.setattr(gitremote, "open_pr", lambda *a: calls.append(a) or "https://github.com/o/shop/pull/7")
    for key, value in change.items():
        setattr(cfg.git, key, value)
    assert ("opens pull requests" in project_kind.ways(cfg)) is opens
    assert ("Let koi open pull requests" in "\n".join(wizard.next_steps(cfg, [], True))) is opens
    monkeypatch.setenv("GITHUB_TOKEN", "x")
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Round the prices")
    run_until_quiet(e)
    assert e.board.get(t.id).status == ("done" if cfg.git.auto_merge else "ready_to_merge")
    assert bool(calls) is bool(e.board.get(t.id).meta.get("pr")) is opens


def test_publishing_and_setup_ask_the_same_rule(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "x")
    monkeypatch.setattr(gitremote, "github_slug", lambda *a: "o/shop")
    monkeypatch.setattr(gitremote, "open_pr", lambda *a: pytest.fail("the rule said no"))
    monkeypatch.setattr(gitremote, "opens_prs", lambda host, git: False)
    cfg = init(cloned(tmp_path)[0])
    assert "leaves finished branches" in project_kind.ways(cfg)
    e, tid, branch = ready(cfg)
    assert f"/compare/trunk...{branch}" in notices(e)


@pytest.mark.parametrize("url, opens", [("git@github.com:o/shop.git", True), ("git@github-work:o/shop.git", True),
                                        ("https://github.example.com/shop.git", False), ("git@gitlab.com:o/shop.git", False)])
def test_the_setup_line_uses_the_github_rule_of_publishing(tmp_path, capsys, monkeypatch, url, opens):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    repo, _ = cloned(tmp_path)
    git("remote", "set-url", "origin", url, cwd=repo)
    init(repo)
    out = capsys.readouterr().out
    assert bool(gitremote.github_slug(repo, "origin")) is opens
    assert ("opens pull requests, you release" in out) is ("koi set config GITHUB_TOKEN" in out) is opens
