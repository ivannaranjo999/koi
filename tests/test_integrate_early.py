"""T-068: after each merge, koi merges the work branch into the other in-flight ticket branches."""

from conftest import git, settle
from test_engine import happy_agent, make_engine

from koi import gitcore, gitmerge


def _setup(cfg, tmp_path, remote=True):
    """A file with two far-apart hunks on main, optionally a bare remote with main pushed."""
    lines = [f"line {i}\n" for i in range(1, 21)]
    (cfg.repo / "app.txt").write_text("".join(lines))
    (cfg.repo / "CHANGELOG.md").write_text("# Changelog\n\n## Unreleased\n")
    git("add", ".", cwd=cfg.repo)
    git("commit", "-q", "-m", "base", cwd=cfg.repo)
    if remote:
        bare = tmp_path / "remote.git"
        git("init", "-q", "--bare", "-b", "main", str(bare), cwd=tmp_path)
        git("remote", "add", "origin", str(bare), cwd=cfg.repo)
        git("push", "-q", "-u", "origin", "main", cwd=cfg.repo)
        cfg.git.push = True
        return bare
    return None


def _branch(cfg, name, edits: dict[int, str], changelog: str | None = None):
    """Create a branch from main that replaces the given 1-based lines of app.txt; back on main afterwards."""
    git("checkout", "-q", "-b", name, "main", cwd=cfg.repo)
    lines = (cfg.repo / "app.txt").read_text().splitlines(keepends=True)
    for n, text in edits.items():
        lines[n - 1] = text + "\n"
    (cfg.repo / "app.txt").write_text("".join(lines))
    if changelog:
        with (cfg.repo / "CHANGELOG.md").open("a") as f:
            f.write(f"- {changelog}\n")
    git("commit", "-qam", f"{name} work", cwd=cfg.repo)
    git("checkout", "-q", "main", cwd=cfg.repo)
    return git("rev-parse", name, cwd=cfg.repo)


def _tickets(e, cfg, b_edits, b_status="review", a_changelog=None, b_changelog=None):
    _branch(cfg, "koi/a", {2: "A changed"}, a_changelog)
    b_head = _branch(cfg, "koi/b", b_edits, b_changelog)
    a = e.board.create("A", status="ready_to_merge", branch="koi/a")
    b = e.board.create("B", status=b_status, branch="koi/b")
    return a, b, b_head


def test_clean_update_merges_work_branch_into_in_flight_branch_and_pushes(cfg, tmp_path):
    bare = _setup(cfg, tmp_path)
    e = make_engine(cfg, happy_agent)
    a, b, b_head = _tickets(e, cfg, {19: "B changed"})
    git("push", "-q", "origin", "koi/b", cwd=cfg.repo)  # B was already published
    assert e.merge(e.board.get(a.id))
    settle(e)
    new = git("rev-parse", "koi/b", cwd=cfg.repo)
    assert new != b_head and gitcore.is_ancestor(cfg.repo, b_head, new)  # merge, not rebase
    assert gitcore.is_ancestor(cfg.repo, "refs/remotes/origin/main", "koi/b")
    content = git("show", "koi/b:app.txt", cwd=cfg.repo)
    assert "A changed" in content and "B changed" in content
    assert git("rev-parse", "refs/heads/koi/b", cwd=bare) == new  # pushed, fast-forward
    t = e.board.get(b.id)
    assert t.status == "review"  # status never reset
    assert t.meta["integrated"] == new[:12]
    assert "branch updated with main" in t.body
    assert "Branch updated" in e.board.handoffs(b.id)[-1].read_text()


def test_unpublished_branch_is_updated_but_not_pushed(cfg, tmp_path):
    bare = _setup(cfg, tmp_path)
    e = make_engine(cfg, happy_agent)
    a, b, b_head = _tickets(e, cfg, {19: "B changed"}, b_status="in_progress")
    assert e.merge(e.board.get(a.id))
    settle(e)
    assert git("rev-parse", "koi/b", cwd=cfg.repo) != b_head
    assert "koi/b" not in git("ls-remote", "--heads", str(bare), cwd=cfg.repo)


def test_conflicting_branch_is_left_unchanged_and_flagged(cfg, tmp_path):
    _setup(cfg, tmp_path)
    e = make_engine(cfg, happy_agent)
    a, b, b_head = _tickets(e, cfg, {2: "B changed the same line"})
    assert e.merge(e.board.get(a.id))  # the conflict never stops the triggering merge
    settle(e)
    assert git("rev-parse", "koi/b", cwd=cfg.repo) == b_head
    t = e.board.get(b.id)
    assert t.meta["conflict_with_base"] is True and t.status == "review"
    assert "conflicts with main" in t.body
    assert not (cfg.runs_dir / f"integrate-{b.id}").exists()
    # the flag clears once the branch merges into main
    git("checkout", "-q", "koi/b", cwd=cfg.repo)
    git("merge", "-q", "-X", "theirs", "main", "-m", "resolve", cwd=cfg.repo)
    git("checkout", "-q", "main", cwd=cfg.repo)
    e.board.update(b.id, status="ready_to_merge")
    assert e.merge(e.board.get(b.id))
    settle(e)
    assert e.board.get(b.id).meta["conflict_with_base"] is False


def test_changelog_union_conflict_resolves(cfg, tmp_path):
    _setup(cfg, tmp_path)
    e = make_engine(cfg, happy_agent)
    a, b, b_head = _tickets(e, cfg, {19: "B changed"}, a_changelog="A line", b_changelog="B line")
    assert e.merge(e.board.get(a.id))
    settle(e)
    log = git("show", "koi/b:CHANGELOG.md", cwd=cfg.repo)
    assert "- A line" in log and "- B line" in log
    assert not e.board.get(b.id).meta.get("conflict_with_base")


def test_branch_with_running_agent_is_never_touched_then_updated_after_the_run(cfg, tmp_path):
    _setup(cfg, tmp_path)
    e = make_engine(cfg, happy_agent)
    a, b, b_head = _tickets(e, cfg, {19: "B changed"}, b_status="in_progress")
    run_id = e.store.add_run(b.id, "programmer", "sonnet")
    e.store.update_run(run_id, status="running")
    assert e.merge(e.board.get(a.id))
    settle(e)
    assert git("rev-parse", "koi/b", cwd=cfg.repo) == b_head
    assert b.id in e.store.get("integrate_pending")
    e.store.update_run(run_id, status="finished")
    e._integrate_pending(b.id)
    settle(e)
    assert git("rev-parse", "koi/b", cwd=cfg.repo) != b_head
    assert e.store.get("integrate_pending") is None


def test_disabled_by_config(cfg, tmp_path):
    _setup(cfg, tmp_path)
    cfg.git.integrate_early = False
    e = make_engine(cfg, happy_agent)
    a, b, b_head = _tickets(e, cfg, {19: "B changed"})
    assert e.merge(e.board.get(a.id))
    settle(e)
    assert git("rev-parse", "koi/b", cwd=cfg.repo) == b_head


def test_push_failure_is_logged_not_fatal(cfg, tmp_path):
    bare = _setup(cfg, tmp_path)
    e = make_engine(cfg, happy_agent)
    a, b, b_head = _tickets(e, cfg, {19: "B changed"})
    git("push", "-q", "origin", "koi/b", cwd=cfg.repo)
    # someone else pushes to koi/b: the plain (never forced) push is refused
    other = tmp_path / "other"
    git("clone", "-q", "-b", "koi/b", str(bare), str(other), cwd=tmp_path)
    git("config", "user.name", "o", cwd=other)
    git("config", "user.email", "o@o", cwd=other)
    (other / "x.txt").write_text("x\n")
    git("add", ".", cwd=other)
    git("commit", "-qm", "theirs", cwd=other)
    git("push", "-q", "origin", "koi/b", cwd=other)
    remote_head = git("rev-parse", "HEAD", cwd=other)
    assert e.merge(e.board.get(a.id))
    settle(e)
    assert git("rev-parse", "refs/heads/koi/b", cwd=bare) == remote_head  # not overwritten
    assert any(r["kind"] == "integrate_error" and "push" in r["message"] for r in e.store.events(50))


def test_update_branch_uptodate_and_fast_forward(cfg, tmp_path):
    _setup(cfg, tmp_path, remote=False)
    head = _branch(cfg, "koi/x", {5: "x"})
    status, info = gitmerge.update_branch(cfg.repo, tmp_path / "ws1", "koi/x", "refs/heads/main", "m")
    assert (status, info) == ("uptodate", head)
    git("branch", "koi/empty", "main", cwd=cfg.repo)  # no own commits
    (cfg.repo / "new.txt").write_text("n\n")
    git("add", ".", cwd=cfg.repo)
    git("commit", "-qm", "more", cwd=cfg.repo)
    status, info = gitmerge.update_branch(cfg.repo, tmp_path / "ws2", "koi/empty", "refs/heads/main", "m")
    assert status == "clean" and info == git("rev-parse", "main", cwd=cfg.repo)
    assert git("rev-parse", "koi/empty", cwd=cfg.repo) == info  # fast-forwarded, no merge commit
