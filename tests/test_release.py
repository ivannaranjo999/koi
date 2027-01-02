"""Releases: version rules, file bumps, changelog roll, and the git side (ff, tag, push, hotfix merge-back)."""

import datetime as dt
import json

import pytest

from conftest import git, settle
from koi import detect, fixed_values, gitcore, gitmerge, release as rel, releases_log
from test_autonomy import _with_remote
from test_engine import happy_agent, make_engine as _make_engine, run_until_quiet

CHANGELOG = "# Changelog\n\n## Unreleased\n\n- Fix a typo\n\n## v0.0.1 (2026-01-01)\n\n- old\n"


def make_engine(cfg, script):
    """Like test_engine.make_engine, but notifications keep their kind (release, release_failed)."""
    e = _make_engine(cfg, script)
    e.notify = lambda msg, tid=None, kind="notice", push=True, short="": e.store.event(kind, msg, tid)
    return e


# ------------------------------------------------------------------ pure functions
@pytest.mark.parametrize("lines, last, want", [
    (["- Fix a typo"], None, "0.1.0"),
    (["- Fix a typo"], "v1.2.3", "1.2.4"),
    (["- Fix a typo", "- Add `koi create release`"], "v1.2.3", "1.3.0"),
    (["- **New** dashboard"], "v1.2.3", "1.3.0"),
    (["- feat: x"], "v1.2.3", "1.3.0"),
    (["- Supports Cargo"], "v1.2.3", "1.3.0"),
    (["- Introduce brains"], "v1.2.3", "1.3.0"),
    (["- Address a crash"], "v1.2.3", "1.2.4"),
    (["- Add x", "- breaking: config renamed"], "v1.2.3", "2.0.0"),
])
def test_next_version_rules(lines, last, want):
    text = "# Changelog\n\n## Unreleased\n\n" + "\n".join(lines) + "\n\n## v1.2.3 (x)\n\n- Add old feature\n"
    assert rel.next_version(text, last) == want


def test_next_version_override():
    assert rel.next_version(CHANGELOG, "v1.2.3", "2.0.0") == "2.0.0"
    assert rel.next_version(CHANGELOG, None, "v0.5.0") == "0.5.0"
    for bad in ("1.2", "banana", "1.2.3-rc1"):
        with pytest.raises(rel.ReleaseError, match="not a version"):
            rel.next_version(CHANGELOG, "v1.2.3", bad)
    for low in ("1.2.3", "1.0.0"):
        with pytest.raises(rel.ReleaseError, match="not greater"):
            rel.next_version(CHANGELOG, "v1.2.3", low)


def test_latest_tag_is_highest_semver():
    assert rel.latest_tag(["v0.9.0", "v0.10.0", "v0.2.1", "nightly", "1.0.0"]) == "v0.10.0"
    assert rel.latest_tag(["nightly"]) is None


def test_roll_changelog():
    out = rel.roll_changelog(CHANGELOG, "0.1.0", "2026-12-08")
    assert out == ("# Changelog\n\n## Unreleased\n\n## v0.1.0 (2026-12-08)\n\n- Fix a typo\n\n"
                   "## v0.0.1 (2026-01-01)\n\n- old\n")
    assert rel.unreleased_lines(out) == []
    with pytest.raises(rel.ReleaseError, match="nothing to release"):
        rel.roll_changelog(out, "0.1.1", "2026-12-08")
    with pytest.raises(rel.ReleaseError, match="nothing to release"):
        rel.roll_changelog("# Changelog\n", "0.1.1", "2026-12-08")


def test_bump_files(tmp_path, monkeypatch):
    assert rel.bump_files(tmp_path, "1.0.0") == []  # nothing there: nothing changed
    (tmp_path / "pyproject.toml").write_text(
        '[build-system]\nversion = "keep"\n\n[project]\nname = "x"\nversion = "0.1.0"\n\n[tool.x]\nversion = "keep"\n')
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "x"\nversion = "0.1.0"\n\n[dependencies]\nfoo = "1"\n')
    (tmp_path / "package.json").write_text('{\n  "name": "x",\n  "version": "0.1.0",\n  "deps": {}\n}\n')
    (tmp_path / "package-lock.json").write_text("{}\n")
    calls = []
    monkeypatch.setattr(rel, "_npm_lock", lambda root: calls.append(root) or True)
    changed = rel.bump_files(tmp_path, "1.0.0")
    assert changed == ["pyproject.toml", "Cargo.toml", "package.json", "package-lock.json"]
    assert calls == [tmp_path]
    py = (tmp_path / "pyproject.toml").read_text()
    assert 'version = "1.0.0"' in py and py.count('version = "keep"') == 2
    assert '[package]\nname = "x"\nversion = "1.0.0"' in (tmp_path / "Cargo.toml").read_text()
    assert (tmp_path / "package.json").read_text() == '{\n  "name": "x",\n  "version": "1.0.0",\n  "deps": {}\n}\n'


def test_bump_skips_lock_without_npm(tmp_path, monkeypatch):
    (tmp_path / "package.json").write_text('{"version": "0.1.0"}\n')
    (tmp_path / "package-lock.json").write_text("{}\n")
    monkeypatch.setattr(rel.shutil, "which", lambda name: None)
    assert rel.bump_files(tmp_path, "0.2.0") == ["package.json"]


# ------------------------------------------------------------------ git side
def _commit(repo, files: dict, msg: str):
    for name, text in files.items():
        (repo / name).write_text(text)
    git("add", ".", cwd=repo)
    git("commit", "-q", "-m", msg, cwd=repo)


def _dev_setup(cfg, tmp_path, entries="- Fix a typo\n"):
    """main has pyproject + changelog; dev (pushed) has one more commit with an Unreleased entry."""
    _commit(cfg.repo, {"pyproject.toml": '[project]\nname = "x"\nversion = "0.0.0"\n',
                       "CHANGELOG.md": "# Changelog\n\n## Unreleased\n"}, "base")
    remote = _with_remote(cfg, tmp_path)
    cfg.git.work_branch = "dev"
    git("checkout", "-q", "-b", "dev", cwd=cfg.repo)
    _commit(cfg.repo, {"CHANGELOG.md": "# Changelog\n\n## Unreleased\n\n" + entries, "f.py": "x = 1\n"}, "T-91: work")
    git("push", "-q", "origin", "dev", cwd=cfg.repo)
    return remote


def test_release_fast_forwards_main_tags_and_pushes(cfg, tmp_path):
    cfg.git.co_author = "off"
    remote = _dev_setup(cfg, tmp_path, "- Add f.py\n")
    cfg.commands.verify = "pytest"
    cfg.limits.verify_cpus = "5"
    e = make_engine(cfg, happy_agent)
    seen_cpus = []
    real = e.runner.run_command
    e.runner.run_command = lambda ws, c, to, name=None, cpus=None: seen_cpus.append(cpus) or real(ws, c, to, name, cpus)
    e.store.set("unreleased_tickets", json.dumps(["T-404"]))
    assert e.release_text() == "released v0.1.0"
    assert [r["tag"] for r in releases_log.recent(e.store)] == ["v0.1.0"]  # the Summary's Released list
    assert seen_cpus == ["5"]  # the release verify gets the merge verify's CPUs, not an agent's
    assert e.runner.verified == [detect.parallel_verify("pytest", detect.verify_cpu_count(cfg.limits.verify_cpus))]
    main, dev = git("rev-parse", "main", cwd=remote), git("rev-parse", "dev", cwd=remote)
    assert main == dev
    assert git("log", "-1", "--format=%s", "main", cwd=remote) == "Release v0.1.0"
    assert git("cat-file", "-t", "v0.1.0", cwd=remote) == "tag"  # annotated
    assert git("rev-parse", "v0.1.0^{commit}", cwd=remote) == main
    assert 'version = "0.1.0"' in git("show", "main:pyproject.toml", cwd=remote)
    log = git("show", "main:CHANGELOG.md", cwd=remote)
    assert f"## Unreleased\n\n## v0.1.0 ({dt.date.today().isoformat()})\n\n- Add f.py" in log
    parents = git("log", "-1", "--format=%P", "main", cwd=remote).split()
    assert len(parents) == 2  # ONE --no-ff merge commit
    assert git("log", "-1", "--format=%b", "main", cwd=remote).strip() == "- Add f.py"
    assert "- Add f.py" in git("tag", "-l", "--format=%(contents)", "v0.1.0", cwd=remote)
    assert git("log", "--first-parent", "--format=%s", "main", cwd=remote).splitlines() == ["Release v0.1.0", "base", "init"]
    assert e.store.get("unreleased_tickets") == "[]"
    # nothing new on dev: nothing to release, nothing pushed
    assert e.release_text().startswith("release failed: nothing to release")
    assert git("rev-parse", "main", cwd=remote) == main
    # next entry is a fix: patch bump from the tag
    git("checkout", "-q", "dev", cwd=cfg.repo)
    git("pull", "-q", "--ff-only", "origin", "dev", cwd=cfg.repo)
    log = (cfg.repo / "CHANGELOG.md").read_text().replace("## Unreleased\n", "## Unreleased\n\n- Fix f.py\n", 1)
    _commit(cfg.repo, {"CHANGELOG.md": log}, "T-2: fix")
    git("push", "-q", "origin", "dev", cwd=cfg.repo)
    assert e.release_text() == "released v0.1.1"
    assert [r["tag"] for r in releases_log.recent(e.store)] == ["v0.1.1", "v0.1.0"]


def test_hotfix_on_main_is_merged_into_dev_first(cfg, tmp_path):
    remote = _dev_setup(cfg, tmp_path)
    e = make_engine(cfg, happy_agent)
    assert e.release_text() == "released v0.1.0"
    # a hotfix lands on main directly
    hot = tmp_path / "hot"
    git("clone", "-q", "-b", "main", str(remote), str(hot), cwd=tmp_path)
    for k, v in (("user.name", "t"), ("user.email", "t@t")):
        git("config", k, v, cwd=hot)
    _commit(hot, {"hotfix.py": "fixed = True\n"}, "hotfix")
    git("push", "-q", "origin", "main", cwd=hot)
    # and more work on dev
    git("fetch", "-q", "origin", cwd=cfg.repo)
    git("checkout", "-q", "-B", "dev", "origin/dev", cwd=cfg.repo)
    text = (cfg.repo / "CHANGELOG.md").read_text().replace("## Unreleased\n", "## Unreleased\n\n- Add g.py\n", 1)
    _commit(cfg.repo, {"CHANGELOG.md": text, "g.py": "g = 1\n"}, "T-2: g")
    git("push", "-q", "origin", "dev", cwd=cfg.repo)
    assert e.release_text() == "released v0.2.0"
    subjects = git("log", "--format=%s", "main", cwd=remote).splitlines()
    assert subjects[0] == "Release v0.2.0"
    assert "Merge main (v0.1.0) into dev" in subjects
    assert git("log", "--first-parent", "--format=%s", "main", cwd=remote).splitlines() == [
        "Release v0.2.0", "hotfix", "Release v0.1.0", "base", "init"]
    files = git("ls-tree", "--name-only", "v0.2.0", cwd=remote).split()
    assert "hotfix.py" in files and "g.py" in files
    assert git("rev-parse", "main", cwd=remote) == git("rev-parse", "dev", cwd=remote)


def test_conflicting_hotfix_stops_before_publishing(cfg, tmp_path):
    remote = _dev_setup(cfg, tmp_path)
    git("checkout", "-q", "main", cwd=cfg.repo)
    _commit(cfg.repo, {"f.py": "x = 'main'\n"}, "hotfix f.py")
    git("push", "-q", "origin", "main", cwd=cfg.repo)
    before = git("ls-remote", str(remote), cwd=tmp_path)
    e = make_engine(cfg, happy_agent)
    out = e.release_text()
    assert out.startswith("release failed: main has commits dev lacks") and "f.py" in out
    assert git("ls-remote", str(remote), cwd=tmp_path) == before
    assert git("tag", "--list", cwd=cfg.repo) == ""


def test_verify_failure_publishes_nothing(cfg, tmp_path):
    remote = _dev_setup(cfg, tmp_path)
    cfg.commands.verify = "pytest"
    e = make_engine(cfg, happy_agent)
    e.runner.verify_result = (1, "1 failed")
    before = git("ls-remote", str(remote), cwd=tmp_path)
    out = e.release_text()
    assert "`pytest` failed" in out and "nothing was published" in out
    assert git("ls-remote", str(remote), cwd=tmp_path) == before
    assert git("tag", "--list", cwd=cfg.repo) == ""


def test_main_moved_meanwhile_is_refused_not_forced(cfg, tmp_path):
    """Someone pushes to main between our fetch and our push: the push is rejected, nothing moves."""
    remote = _dev_setup(cfg, tmp_path)
    cfg.commands.verify = "pytest"
    e = make_engine(cfg, happy_agent)
    hot = tmp_path / "hot"
    git("clone", "-q", "-b", "main", str(remote), str(hot), cwd=tmp_path)
    for k, v in (("user.name", "t"), ("user.email", "t@t")):
        git("config", k, v, cwd=hot)

    def sneaky(repo, command, timeout_s, name=None, cpus=None):
        _commit(hot, {"late.py": "late\n"}, "late")
        git("push", "-q", "origin", "main", cwd=hot)
        return 0, "ok"

    e.runner.run_command = sneaky
    dev_before = git("rev-parse", "dev", cwd=remote)
    assert e.release_text().startswith("release failed")
    assert git("log", "-1", "--format=%s", "main", cwd=remote) == "late"
    assert git("rev-parse", "dev", cwd=remote) == dev_before  # atomic: dev did not move either
    assert git("tag", "--list", cwd=remote) == "" and git("tag", "--list", cwd=cfg.repo) == ""


def test_existing_tag_and_bad_version_refused(cfg, tmp_path):
    _dev_setup(cfg, tmp_path)
    git("tag", "v0.1.0", "main", cwd=cfg.repo)
    e = make_engine(cfg, happy_agent)
    assert "not greater" in e.release_text("0.1.0")
    assert "not a version" in e.release_text("next")
    assert e.release_text("0.3.0") == "released v0.3.0"


def test_advance_local_branch_refuses_non_ff(repo):
    base = git("rev-parse", "HEAD", cwd=repo)
    git("checkout", "-q", "-b", "side", cwd=repo)
    _commit(repo, {"a": "1"}, "side")
    side = git("rev-parse", "HEAD", cwd=repo)
    git("checkout", "-q", "main", cwd=repo)
    _commit(repo, {"b": "1"}, "main moved")
    with pytest.raises(gitcore.GitError, match="not an ancestor"):
        gitmerge.advance_local_branch(repo, "main", side)
    gitmerge.advance_local_branch(repo, "new", base)
    assert git("rev-parse", "new", cwd=repo) == base


def test_two_releases_one_first_parent_commit_each_no_conflict(cfg, tmp_path):
    remote = _dev_setup(cfg, tmp_path, "- Add f.py\n")
    e = make_engine(cfg, happy_agent)
    assert e.release_text() == "released v0.1.0"
    for n in (1, 2):
        if n == 2:  # hotfix touching the same file straight on main
            hot = tmp_path / "hot"
            git("clone", "-q", "-b", "main", str(remote), str(hot), cwd=tmp_path)
            for k, v in (("user.name", "t"), ("user.email", "t@t")):
                git("config", k, v, cwd=hot)
            _commit(hot, {"f.py": "x = 'hot'\n"}, "hotfix")
            git("push", "-q", "origin", "main", cwd=hot)
        git("fetch", "-q", "origin", cwd=cfg.repo)
        git("checkout", "-q", "-B", "dev", "origin/dev", cwd=cfg.repo)
        text = (cfg.repo / "CHANGELOG.md").read_text().replace("## Unreleased\n", f"## Unreleased\n\n- Add g{n}\n", 1)
        _commit(cfg.repo, {"CHANGELOG.md": text, f"g{n}.py": "g = 1\n"}, f"T-{n}: g")
        git("push", "-q", "origin", "dev", cwd=cfg.repo)
        assert e.release_text() == f"released v0.{n + 1}.0"
        assert git("rev-parse", "main", cwd=remote) == git("rev-parse", "dev", cwd=remote)
        assert git("rev-parse", "origin/main", cwd=cfg.repo) == git("rev-parse", "origin/dev", cwd=cfg.repo)
    firsts = git("log", "--first-parent", "--format=%s", "main", cwd=remote).splitlines()
    # one new first-parent commit per release (the hotfix pushed straight to main is the only extra)
    assert firsts[:4] == ["Release v0.3.0", "hotfix", "Release v0.2.0", "Release v0.1.0"]


def test_release_local_only_makes_merge_commit(cfg):
    _commit(cfg.repo, {"CHANGELOG.md": "# Changelog\n\n## Unreleased\n"}, "base")
    cfg.git.work_branch = "dev"
    git("checkout", "-q", "-b", "dev", cwd=cfg.repo)
    _commit(cfg.repo, {"CHANGELOG.md": "# Changelog\n\n## Unreleased\n\n- Fix x\n"}, "T-1: x")
    e = make_engine(cfg, happy_agent)
    assert e.release_text() == "released v0.1.0"
    assert git("rev-parse", "main", cwd=cfg.repo) == git("rev-parse", "dev", cwd=cfg.repo)
    assert len(git("log", "-1", "--format=%P", "main", cwd=cfg.repo).split()) == 2
    assert git("rev-parse", "v0.1.0^{commit}", cwd=cfg.repo) == git("rev-parse", "main", cwd=cfg.repo)


def test_section_text():
    text = "# C\n\n## Unreleased\n\n## v1.0.0 (2026-01-01)\n\n- a\n- b\n\n## v0.9.0 (x)\n\n- old\n"
    assert rel.section_text(text, "1.0.0") == "- a\n- b"
    assert rel.section_text(text, "2.0.0") == ""


def test_koi_dev_work_branch_cannot_clash_with_ticket_branches(repo):
    # ticket branches are koi/T-<n>-<slug>; none can be `koi` itself or `koi/dev`
    git("branch", "koi/T-001-thing", cwd=repo)
    git("branch", "koi/dev", cwd=repo)
    assert "koi/dev" in git("branch", "--list", "koi/dev", cwd=repo)


def test_new_projects_default_to_koi_dev():
    import inspect
    from koi import projects
    assert inspect.signature(projects.init_project).parameters["work_branch"].default == "koi/dev"


def test_single_branch_local_repo_tags_main(cfg):
    _commit(cfg.repo, {"CHANGELOG.md": "# Changelog\n\n## Unreleased\n\n- Fix x\n"}, "T-1: x")
    e = make_engine(cfg, happy_agent)
    assert e.release_text() == "released v0.1.0"
    assert git("log", "-1", "--format=%s", "main", cwd=cfg.repo) == "Release v0.1.0"
    assert git("rev-parse", "v0.1.0^{commit}", cwd=cfg.repo) == git("rev-parse", "main", cwd=cfg.repo)
    assert "## v0.1.0" in (cfg.repo / "CHANGELOG.md").read_text()  # clean checkout was fast-forwarded
    assert e.release_text().startswith("release failed: nothing to release")


# ------------------------------------------------------------------ automatic releases
def changelog_agent(role, spec):
    if role in ("programmer", "builder"):
        repo = spec.workdir / "repo"
        log = repo / "CHANGELOG.md"
        log.write_text(log.read_text().replace("## Unreleased\n", f"## Unreleased\n\n- Fix {spec.ticket_id}\n", 1))
    happy_agent(role, spec)


def _auto_setup(cfg, tmp_path, monkeypatch):
    _commit(cfg.repo, {"CHANGELOG.md": "# Changelog\n\n## Unreleased\n"}, "base")
    remote = _with_remote(cfg, tmp_path)
    cfg.git.work_branch = "dev"
    monkeypatch.setattr(fixed_values, "RELEASE_DEBOUNCE_MINUTES", 0)  # tests merge and release in one go; the debounce has its own test
    return remote


def test_auto_release_when_idle(cfg, tmp_path, monkeypatch):
    remote = _auto_setup(cfg, tmp_path, monkeypatch)
    e = make_engine(cfg, changelog_agent)
    e.release_model_fn = lambda prompt, model: "YES: a complete fix"  # one ticket: unclear, so the model decides
    t = e.board.create("Ship it")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "done"
    assert git("log", "-1", "--format=%s", "main", cwd=remote) == "Release v0.1.0"
    assert git("rev-parse", "main", cwd=remote) == git("rev-parse", "dev", cwd=remote)
    notes = [ev["message"] for ev in e.store.events(50) if ev["kind"] == "release"]
    assert len(notes) == 1 and "v0.1.0" in notes[0] and t.id in notes[0]
    assert e.unreleased_tickets() == []


def test_manual_release_mode_never_releases(cfg, tmp_path, monkeypatch):
    remote = _auto_setup(cfg, tmp_path, monkeypatch)
    cfg.git.release = "manual"
    e = make_engine(cfg, changelog_agent)
    t = e.board.create("Ship it")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "done"
    assert [x.id for x in e.unreleased_tickets()] == [t.id]
    assert git("tag", "--list", cwd=remote) == ""


def test_auto_release_every_n_while_not_idle(cfg, tmp_path, monkeypatch):
    remote = _auto_setup(cfg, tmp_path, monkeypatch)
    e = make_engine(cfg, changelog_agent)
    e.release_model_fn = lambda p, m: pytest.fail("model must not be asked")
    parent = e.board.create("Waiting for you", status="needs_human")  # project never becomes idle
    e.board.create("Sibling", status="needs_human", parent=parent.id)
    t = e.board.create("Ship it", parent=parent.id)  # an open sibling: no finished-feature trigger
    run_until_quiet(e)
    assert e.board.get(t.id).status == "done"
    assert git("tag", "--list", cwd=remote) == ""  # one ticket of an idea that is not finished waits
    monkeypatch.setattr(fixed_values, "RELEASE_EVERY", 1)
    e.store.set("release_decision_key", None)  # judge again
    e.tick()
    assert git("tag", "--list", cwd=remote) == ""  # open parent still holds it


def test_failed_auto_release_backs_off_and_notifies_once(cfg, tmp_path, monkeypatch):
    remote = _auto_setup(cfg, tmp_path, monkeypatch)
    cfg.commands.verify = "pytest"
    cfg.git.release = "manual"
    e = make_engine(cfg, changelog_agent)
    e.release_model_fn = lambda prompt, model: "YES: ship"
    e.board.create("Ship it")
    run_until_quiet(e)
    cfg.git.release = "auto"
    e.store.set("release_decision_key", None)
    e.runner.verify_result = (1, "boom")
    n = len(e.runner.verified)
    for _ in range(5):
        e.tick()
        settle(e)  # its tests run beside the loop
    assert len(e.runner.verified) == n + 1  # one attempt, then wait REMOTE_SYNC_MINUTES
    e.store.set("release_failed_at", "2000-01-01T00:00:00+00:00")
    e.tick()
    settle(e)
    assert len(e.runner.verified) == n + 2
    kinds = [ev["kind"] for ev in e.store.events(100)]
    assert kinds.count("release_failed") == 1  # notified and logged once; the identical repeat is silent
    assert git("tag", "--list", cwd=remote) == ""
    e.runner.verify_result = (0, "ok")
    e.store.set("release_failed_at", "2000-01-01T00:00:00+00:00")
    e.tick()
    settle(e)
    assert git("tag", "--list", cwd=remote) == "v0.1.0"
    assert e.store.get("release_failed_at") is None


def test_self_update_only_after_a_release_on_the_release_branch(cfg, tmp_path):
    _dev_setup(cfg, tmp_path, "- Add f.py\n")
    cfg.git.self_update = True
    e = make_engine(cfg, happy_agent)
    assert e.release_text() == "released v0.1.0"
    assert not e.self_updated  # koi's checkout is on dev, not the release branch: no restart, but a notice
    assert any(ev["kind"] == "release_failed" for ev in e.store.events(10))
    git("checkout", "-q", "dev", cwd=cfg.repo)
    _commit(cfg.repo, {"CHANGELOG.md": (cfg.repo / "CHANGELOG.md").read_text().replace(
        "## Unreleased\n", "## Unreleased\n\n- Fix f.py\n", 1)}, "T-2: fix")
    git("push", "-q", "origin", "dev", cwd=cfg.repo)
    git("checkout", "-q", "main", cwd=cfg.repo)
    assert e.release_text() == "released v0.1.1"
    assert e.self_updated
    assert git("rev-parse", "HEAD", cwd=cfg.repo) == git("rev-parse", "v0.1.1^{commit}", cwd=cfg.repo)


def test_release_without_self_update_never_flags(cfg, tmp_path):
    _dev_setup(cfg, tmp_path, "- Add f.py\n")
    git("checkout", "-q", "main", cwd=cfg.repo)
    e = make_engine(cfg, happy_agent)
    assert e.release_text() == "released v0.1.0"
    assert not e.self_updated


def test_self_update_of_a_koi_checkout_stays_off_until_it_is_set(tmp_path):
    from koi import config, paths, settings
    repo = tmp_path / "koi"
    (repo / "src/koi").mkdir(parents=True)
    (repo / "pyproject.toml").write_text('[project]\nname = "koi"\nversion = "0.1.0"\n')
    (repo / "src/koi/cli.py").write_text("")
    git("init", "-q", cwd=repo)
    paths.projects_config_dir().mkdir(parents=True)
    paths.project_config("koi").write_text(f"project: {{repo: {repo}}}\ngit:\n  release_branch: main\n")
    assert config.load("koi").git.self_update is False
    assert settings.find("git.self_update").default is False
    paths.project_config("koi").write_text(f"project: {{repo: {repo}}}\ngit:\n  self_update: true\n")
    assert config.load("koi").git.self_update is True


def test_idle_release_ignores_release_every_and_open_parent(cfg, tmp_path, monkeypatch):
    remote = _auto_setup(cfg, tmp_path, monkeypatch)
    e = make_engine(cfg, changelog_agent)
    e.release_model_fn = lambda p, m: pytest.fail("model must not be asked")
    t = e.board.create("Ship it")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "done"
    assert git("tag", "--list", cwd=remote) == "v0.1.0"  # idle: no model, no count needed


def test_release_commits_credit_every_requester_once(cfg, tmp_path):
    remote = _dev_setup(cfg, tmp_path, "- Add f.py\n")
    ids = []
    for who in ("Ada <ada@example.com>", "Bo <bo@example.com>", "Ada <ada@example.com>", None):
        meta = {"requested_by": who} if who else {}
        ids.append(_ticket_id(cfg, meta))
    e = make_engine(cfg, happy_agent)
    e.store.set("unreleased_tickets", json.dumps(ids))
    assert e.release_text() == "released v0.1.0"
    msg = git("log", "-1", "--format=%B", "main", cwd=remote)
    assert msg.rstrip().endswith("\n\nCo-authored-by: koi <koi@localhost>\nCo-authored-by: Ada <ada@example.com>\nCo-authored-by: Bo <bo@example.com>")
    assert msg.count("Co-authored-by: Ada") == 1
    assert "Co-authored-by" not in git("tag", "-l", "--format=%(contents)", "v0.1.0", cwd=remote)


def _ticket_id(cfg, meta):
    from koi.board import Board
    return Board(cfg.board_dir).create("t", "", status="done", **meta).id


def test_partial_notes_helper():
    inc = [("T-142", "T-138"), ("T-150", "T-149"), ("T-160", None), ("T-170", "T-gone")]
    out = rel.partial_notes(inc, {"T-138": (2, 3), "T-149": (2, 2)})
    assert out == ["- T-142: part 2 of 3 of T-138 (more follows in a later release)"]
    assert rel.partial_notes(inc[1:], {"T-149": (2, 2)}) == []


def test_release_notes_mark_partly_finished_ideas(cfg, tmp_path):
    from koi.board import Board
    remote = _dev_setup(cfg, tmp_path, "- Add f.py\n")
    b = Board(cfg.board_dir)
    parent = b.create("idea", "", status="split")
    kids = [b.create(f"k{i}", "", status=s, parent=parent.id) for i, s in enumerate(["done", "done", "planned"])]
    e = make_engine(cfg, happy_agent)
    e.store.set("unreleased_tickets", json.dumps([kids[1].id]))
    assert e.release_text() == "released v0.1.0"
    tag = git("tag", "-l", "--format=%(contents)", "v0.1.0", cwd=remote)
    assert f"{kids[1].id}: part 2 of 3 of {parent.id}" in tag
    assert "Partly finished ideas:" in tag


def test_repair_changelog_moves_only_new_lines_from_released_sections():
    from koi.release import repair_changelog

    tag = "# Changelog\n\n## Unreleased\n\n## v0.4.2 (2026-01-01)\n\n- old\n"
    text = "# Changelog\n\n## Unreleased\n\n## v0.4.2 (2026-01-01)\n\n- old\n- stray\n\n## v0.4.1 (x)\n\n- older\n"
    new, moved = repair_changelog(text, tag)
    assert moved == ["- stray", "- older"]  # "older" is not in the tag text either
    assert new.index("- stray") < new.index("## v0.4.2") and "- old\n" in new
    same, none = repair_changelog(tag, tag)
    assert same == tag and none == []


def test_repair_changelog_creates_missing_heading_and_handles_no_tag():
    from koi.release import repair_changelog, unreleased_lines

    new, moved = repair_changelog("# Changelog\n\n## v0.1.0 (x)\n\n- a\n", "# Changelog\n")
    assert moved == ["- a"] and unreleased_lines(new) == ["- a"]
    new, moved = repair_changelog("# Changelog\n\n## Unreleased\n\n- b\n", "")
    assert moved == [] and new.endswith("- b\n")


OLD_VERSIONS = ("# Changelog\n\n## Unreleased\n\n## v0.2.0 (b)\n\n- new thing\n\n"
                "## v0.1.0 (a)\n\n- a long first line\n- a second line\n")


@pytest.mark.parametrize("rewritten", [
    "- a long first line\n",  # a line removed
    "- first and second, short\n",  # both lines merged into one
    "- a long first line\n- second, short\n",  # one line edited
])
def test_repair_changelog_leaves_a_rewritten_section(rewritten):
    from koi.release import repair_changelog

    text = OLD_VERSIONS.replace("- a long first line\n- a second line\n", rewritten)
    assert repair_changelog(text, OLD_VERSIONS) == (text, [])


def test_repair_changelog_moves_a_late_line_beside_a_rewritten_section():
    from koi.release import repair_changelog, unreleased_lines

    rewritten = OLD_VERSIONS.replace("- a long first line\n- a second line\n", "- short\n")
    new, moved = repair_changelog(rewritten.replace("- new thing\n", "- new thing\n- late\n"), OLD_VERSIONS)
    assert moved == ["- late"] == unreleased_lines(new)
    assert new.endswith("## v0.1.0 (a)\n\n- short\n")


@pytest.mark.parametrize("heading", ["## v0.1.0 to v0.2.0", "## v0.1.0"])
def test_repair_changelog_leaves_regrouped_or_renamed_headings(heading):
    from koi.release import repair_changelog

    text = f"# Changelog\n\n## Unreleased\n\n{heading}\n\n- both in short\n"
    assert repair_changelog(text, OLD_VERSIONS) == (text, [])


def _released_once(cfg, tmp_path):
    remote = _dev_setup(cfg, tmp_path, "- Add f.py\n")
    e = make_engine(cfg, happy_agent)
    assert e.release_text() == "released v0.1.0"
    git("checkout", "-q", "dev", cwd=cfg.repo)
    git("pull", "-q", "origin", "dev", cwd=cfg.repo)
    return remote, e


def test_release_repairs_bullet_landed_in_released_section(cfg, tmp_path):
    remote, e = _released_once(cfg, tmp_path)
    log = (cfg.repo / "CHANGELOG.md").read_text()
    _commit(cfg.repo, {"CHANGELOG.md": log.replace("- Add f.py", "- Add f.py\n- Add g.py"), "g.py": "g = 1\n"},
            "T-2: g (merged by koi)")
    git("push", "-q", "origin", "dev", cwd=cfg.repo)
    assert e.release_text() == "released v0.2.0"
    out = git("show", "main:CHANGELOG.md", cwd=remote)
    new = out.index("## v0.2.0")
    assert out.index("- Add g.py") > new and out.index("- Add g.py") < out.index("## v0.1.0")
    assert out.count("- Add f.py") == 1 and out.index("- Add f.py") > out.index("## v0.1.0")


def test_release_keeps_a_shortened_old_version_in_place(cfg, tmp_path):
    remote, e = _released_once(cfg, tmp_path)
    log = (cfg.repo / "CHANGELOG.md").read_text()
    shorter = log.replace("- Add f.py", "- f.py, in short").replace("## Unreleased\n", "## Unreleased\n\n- Add g.py\n")
    _commit(cfg.repo, {"CHANGELOG.md": shorter, "g.py": "g = 1\n"}, "T-2: g (merged by koi)")
    git("push", "-q", "origin", "dev", cwd=cfg.repo)
    assert e.release_text() == "released v0.2.0"
    out = git("show", "main:CHANGELOG.md", cwd=remote)
    assert out.index("- f.py, in short") > out.index("## v0.1.0")
    assert "f.py" not in git("tag", "-l", "--format=%(contents)", "v0.2.0", cwd=remote)


def test_release_generates_line_for_ticket_without_changelog_entry(cfg, tmp_path):
    remote, e = _released_once(cfg, tmp_path)
    t = e.board.create("Fix the thing", status="done")
    _commit(cfg.repo, {"g.py": "g = 1\n"}, f"{t.id}: work (merged by koi)")
    git("push", "-q", "origin", "dev", cwd=cfg.repo)
    assert e.unreleased_tickets() == []  # the store list lost it
    assert e.release_text().startswith("released v")
    assert f"- Fix the thing ({t.id})" in git("show", "main:CHANGELOG.md", cwd=remote)


def test_release_inputs_count_tickets_merged_per_git(cfg, tmp_path):
    remote, e = _released_once(cfg, tmp_path)
    t = e.board.create("Fix the thing", status="done")
    _commit(cfg.repo, {"g.py": "g = 1\n"}, f"{t.id}: work (merged by koi)")
    assert [x.id for x in e._release_inputs()[0]] == [t.id]


def test_auto_release_waits_for_a_merge_in_flight(cfg):
    e = _make_engine(cfg, lambda *a, **k: None)
    called = []
    monkey = e._decide_release
    e._decide_release = lambda: called.append(1) or monkey()
    e._merges["T-001"] = {"members": []}
    e.auto_release()
    assert called == []
    e._merges.clear()
    e._landing = "T-001"
    e.auto_release()
    assert called == []
    e._landing = None
    e.auto_release()
    assert called == [1]
