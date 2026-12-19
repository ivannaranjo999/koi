"""git rerere memory of tested conflict resolutions (T-319): real git, no AI."""
import shutil

from conftest import git, settle
from koi import gitops, paths
from test_conflicts import _replace, _scenario, resolving_agent
from test_merge_land import _events


def _conflict_repo(tmp_path):
    """A repo with branch `feat` and `main` both changing line 1 of f.txt."""
    r = tmp_path / "r"
    r.mkdir()
    git("init", "-q", "-b", "main", cwd=r)
    git("config", "user.name", "t", cwd=r)
    git("config", "user.email", "t@t", cwd=r)
    (r / "f.txt").write_text("a\nb\nc\n")
    git("add", ".", cwd=r)
    git("commit", "-q", "-m", "start", cwd=r)
    git("checkout", "-q", "-b", "feat", cwd=r)
    (r / "f.txt").write_text("feat\nb\nc\n")
    git("commit", "-qam", "feat", cwd=r)
    git("checkout", "-q", "main", cwd=r)
    (r / "f.txt").write_text("main\nb\nc\n")
    git("commit", "-qam", "main", cwd=r)
    return r


def _ws(host, ws):
    gitops.prepare_workspace(host, ws, "main", None)
    git("fetch", "-q", str(host), "+refs/heads/feat:refs/heads/feat", cwd=ws)


def _resolve_and_commit(ws):
    (ws / "f.txt").write_text("both\nb\nc\n")
    git("add", "f.txt", cwd=ws)
    gitops.conclude_merge(ws)


def test_rerere_dir_is_under_project_state():
    assert paths.rerere_dir("p") == paths.project_state_dir("p") / "rr-cache"


def test_resolution_is_replayed_in_a_fresh_workspace(tmp_path):
    host, cache = _conflict_repo(tmp_path), tmp_path / "cache"
    ws1 = tmp_path / "ws1"
    _ws(host, ws1)
    gitops.enable_rerere(ws1, cache)  # no cache dir yet: works
    ok, files, replayed = gitops.merge_with_memory(ws1, "feat", "m")
    assert (ok, files, replayed) == (False, ["f.txt"], [])
    _resolve_and_commit(ws1)
    gitops.save_rerere(ws1, cache)
    shutil.rmtree(ws1)
    assert cache.is_dir() and any(cache.iterdir())  # survives the workspace
    ws2 = tmp_path / "ws2"
    _ws(host, ws2)
    gitops.enable_rerere(ws2, cache)
    ok, sha, replayed = gitops.merge_with_memory(ws2, "feat", "m")
    assert ok and replayed == ["f.txt"] and sha == git("rev-parse", "HEAD", cwd=ws2)
    assert (ws2 / "f.txt").read_text() == "both\nb\nc\n"
    assert not gitops.merging(ws2)


def test_unsaved_resolution_is_not_replayed(tmp_path):
    host, cache = _conflict_repo(tmp_path), tmp_path / "cache"
    ws1 = tmp_path / "ws1"
    _ws(host, ws1)
    gitops.enable_rerere(ws1, cache)
    gitops.merge_with_memory(ws1, "feat", "m")
    _resolve_and_commit(ws1)  # never saved (e.g. its verify failed)
    ws2 = tmp_path / "ws2"
    _ws(host, ws2)
    gitops.enable_rerere(ws2, cache)
    ok, files, replayed = gitops.merge_with_memory(ws2, "feat", "m")
    assert not ok and files == ["f.txt"] and replayed == []


def test_partial_replay_leaves_the_rest_in_place(tmp_path):
    host, cache = _conflict_repo(tmp_path), tmp_path / "cache"
    ws1 = tmp_path / "ws1"
    _ws(host, ws1)
    gitops.enable_rerere(ws1, cache)
    gitops.merge_with_memory(ws1, "feat", "m")
    _resolve_and_commit(ws1)
    gitops.save_rerere(ws1, cache)
    for branch, text in (("feat", "feat\n"), ("main", "main\n")):  # a second conflict memory does not know
        git("checkout", "-q", branch, cwd=host)
        (host / "g.txt").write_text(text)
        git("add", ".", cwd=host)
        git("commit", "-qm", "g", cwd=host)
    ws2 = tmp_path / "ws2"
    _ws(host, ws2)
    gitops.enable_rerere(ws2, cache)
    ok, files, replayed = gitops.merge_with_memory(ws2, "feat", "m")
    assert not ok and files == ["g.txt"] and replayed == []
    assert gitops.merging(ws2)  # left in place for the rules / resolver


def test_clean_merge_reports_nothing_replayed(tmp_path):
    host = _conflict_repo(tmp_path)
    git("checkout", "-q", "feat", cwd=host)
    git("reset", "-q", "--hard", "main~1", cwd=host)
    (host / "h.txt").write_text("h\n")
    git("add", ".", cwd=host)
    git("commit", "-qm", "h", cwd=host)
    ws = tmp_path / "ws"
    _ws(host, ws)
    gitops.enable_rerere(ws, tmp_path / "cache")
    ok, sha, replayed = gitops.merge_with_memory(ws, "feat", "m")
    assert ok and replayed == []


def test_engine_replays_without_the_resolver(cfg, tmp_path):
    e, t, remote = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")},
                             {"app.py": _replace(1, "feature\n")})
    before = git("rev-parse", "main", cwd=cfg.repo)
    tip = git("rev-parse", t.meta["branch"], cwd=cfg.repo)
    assert e.merge(t) is False  # the resolver runs
    settle(e)
    e.check_runs()
    for _ in range(8):
        settle(e)
    assert e.board.get(t.id).status == "done" and len(e.runner.started) == 1
    assert paths.rerere_dir(cfg.name).is_dir()
    # undo the landing: the same merge has to be redone from scratch
    git("reset", "-q", "--hard", before, cwd=cfg.repo)
    git("push", "-q", "-f", "origin", "main", cwd=cfg.repo)
    git("branch", "-f", t.meta["branch"], tip, cwd=cfg.repo)
    e.board.update(t.id, status="ready_to_merge")
    assert e.merge(t) is True
    for _ in range(4):
        settle(e)
    assert len(e.runner.started) == 1  # no second resolver run
    assert "resolution replayed from memory (no AI)" in " ".join(_events(e, t.id))
    d = [x for x in e.store.decisions(None, 20) if x["kind"] == "merge"][0]
    assert d["data"]["conflict"] == "replayed"
    assert "base and feature" in git("show", "main:app.py", cwd=remote)


def _drive(e):
    for _ in range(8):
        settle(e)
        e.check_runs()


def test_failed_verify_is_never_saved(cfg, tmp_path):
    cfg.git.verify_command = "make test"
    e, t, remote = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")},
                             {"app.py": _replace(1, "feature\n")})
    e.runner.verify_result = (1, "boom")
    e.merge(t)
    _drive(e)
    assert e.runner.started and e.board.get(t.id).status != "done"
    assert not paths.rerere_dir(cfg.name).exists()


def test_replay_that_fails_the_tests_clears_the_memory_and_calls_the_resolver(cfg, tmp_path):
    cfg.git.verify_command = "make test"
    e, t, remote = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")},
                             {"app.py": _replace(1, "feature\n")})
    before = git("rev-parse", "main", cwd=cfg.repo)
    tip = git("rev-parse", t.meta["branch"], cwd=cfg.repo)
    e.merge(t)
    _drive(e)
    assert e.board.get(t.id).status == "done" and len(e.runner.started) == 1
    git("reset", "-q", "--hard", before, cwd=cfg.repo)
    git("push", "-q", "-f", "origin", "main", cwd=cfg.repo)
    git("branch", "-f", t.meta["branch"], tip, cwd=cfg.repo)
    e.board.update(t.id, status="ready_to_merge")
    e.runner.verify_result = (1, "boom")
    e.merge(t)
    _drive(e)
    msgs = " ".join(_events(e, t.id))
    assert "resolution replayed from memory" in msgs and "memory cleared" in msgs
    assert not paths.rerere_dir(cfg.name).exists()
    assert len(e.runner.started) >= 2  # the resolver ran again (its own result fails the fake verify too)
    assert e.board.get(t.id).meta.get("bounces", 0) == 0
