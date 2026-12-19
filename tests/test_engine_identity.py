"""Commit identity and requester trailers."""

import pytest


from conftest import git, write_result
from engine_helpers import happy_agent, make_engine, run_until_quiet


def test_agent_workspace_carries_requester_trailer(cfg):
    cfg.git.co_author = None
    cfg.git.commit_identity = "koi-author"
    e = make_engine(cfg, happy_agent)
    t = e.board.create("credit", "", status="planned", requested_by="Ada <ada@example.com>")
    assert e._identity([t]) == (None, ["Co-authored-by: Ada <ada@example.com>"])
    cfg.git.co_author = "off"
    assert e._identity([t]) == (None, [])
    assert e._identity([e.board.create("none", "")]) == (None, [])


_FMT = "%an|%ae|%cn|%B"


@pytest.fixture
def real_ident(monkeypatch):
    """Drop the hermetic GIT_AUTHOR_*/GIT_COMMITTER_* overrides so the workspace's git config decides."""
    for who in ("AUTHOR", "COMMITTER"):
        for k in ("NAME", "EMAIL"):
            monkeypatch.delenv(f"GIT_{who}_{k}", raising=False)


def _log(repo, ref="main", n=1):
    return git("log", f"-{n}", f"--format={_FMT}", ref, cwd=repo)


def _identity_run(cfg, mode, requested_by="Ada <ada@example.com>"):
    cfg.git.co_author = None
    cfg.git.commit_identity = mode
    envs = []

    def agent(role, spec, verdicts=None):
        envs.append((role, spec.env))
        happy_agent(role, spec, verdicts)
    e = make_engine(cfg, agent)
    e.envs = envs
    t = e.board.create("Add feature", requested_by=requested_by) if requested_by else e.board.create("Add feature")
    run_until_quiet(e)
    t = e.board.get(t.id)
    assert t.status == "ready_to_merge"
    return e, t


def test_human_author_on_agent_commit_and_merge(cfg, real_ident):
    e, t = _identity_run(cfg, "human-author")
    first = _log(cfg.repo, t.meta["branch"])
    assert first.startswith("Ada|ada@example.com|koi|")
    assert "Co-authored-by: koi <koi@localhost>" in first
    assert e.runner.started and e.merge(e.board.get(t.id))
    merged = _log(cfg.repo)
    assert "(merged by koi)" in merged and merged.startswith("Ada|ada@example.com|koi|")
    assert "Co-authored-by: koi <koi@localhost>" in merged
    env = [x for r, x in e.envs if r == "programmer"][0]
    assert env["GIT_AUTHOR_NAME"] == "Ada" and env["GIT_AUTHOR_EMAIL"] == "ada@example.com"
    assert env["GIT_COMMITTER_NAME"] == "koi" and env["GIT_COMMITTER_EMAIL"] == "koi@localhost"


def test_ticket_without_requester_uses_repo_identity(cfg, real_ident):
    e, t = _identity_run(cfg, "human-author", requested_by=None)
    first = _log(cfg.repo, t.meta["branch"])
    assert first.startswith("t|t@t|koi|") and "Co-authored-by: koi <koi@localhost>" in first


def test_no_git_identity_keeps_koi_author(cfg, real_ident):
    git("config", "--unset", "user.name", cwd=cfg.repo)
    git("config", "--unset", "user.email", cwd=cfg.repo)
    e, t = _identity_run(cfg, "human-author", requested_by=None)
    first = _log(cfg.repo, t.meta["branch"])
    assert first.startswith("koi|koi@localhost|koi|") and "Co-authored-by" not in first


def test_koi_author_reproduces_old_output(cfg, real_ident):
    e, t = _identity_run(cfg, "koi-author")
    first = _log(cfg.repo, t.meta["branch"])
    assert first.startswith("koi|koi@localhost|koi|") and "Co-authored-by: Ada <ada@example.com>" in first
    assert "Co-authored-by: koi" not in first
    env = [x for r, x in e.envs if r == "programmer"][0]
    assert env["GIT_AUTHOR_NAME"] == "koi" and env["GIT_AUTHOR_EMAIL"] == "koi@localhost"


def test_identity_off_adds_nothing(cfg, real_ident):
    e, t = _identity_run(cfg, "off")
    first = _log(cfg.repo, t.meta["branch"])
    assert first.startswith("koi|koi@localhost|koi|") and "Co-authored-by" not in first


def _release_msg(cfg, no_human=False):
    def agent(role, spec, verdicts=None):
        if role == "programmer":
            (spec.workdir / "repo" / "CHANGELOG.md").write_text("# Changelog\n\n## Unreleased\n- feature\n")
            git("add", ".", cwd=spec.workdir / "repo")
            git("commit", "-q", "-m", f"{spec.ticket_id}: x", cwd=spec.workdir / "repo")
            write_result(spec, {"status": "success", "summary": "built"})
        else:
            happy_agent(role, spec, verdicts)
    cfg.git.co_author = None
    if no_human:
        git("config", "--unset", "user.name", cwd=cfg.repo)
        git("config", "--unset", "user.email", cwd=cfg.repo)
    cfg.git.commit_identity = "human-author"
    cfg.git.work_branch = "dev"
    e = make_engine(cfg, agent)
    t = e.board.create("Add feature", requested_by="Ada <ada@example.com>")
    run_until_quiet(e)
    assert e.merge(e.board.get(t.id))
    e.release()
    return _log(cfg.repo, "main")


def test_release_merge_author_is_project_human_with_requesters(cfg, real_ident):
    msg = _release_msg(cfg)
    assert msg.startswith("t|t@t|koi|Release v")
    assert "Co-authored-by: koi <koi@localhost>" in msg and "Co-authored-by: Ada <ada@example.com>" in msg
    assert msg.count("Co-authored-by: Ada") == 1


def test_release_without_project_human_stays_koi_authored(cfg, real_ident):
    msg = _release_msg(cfg, no_human=True)
    assert msg.startswith("koi|koi@localhost|koi|Release v")
    assert "Co-authored-by: Ada <ada@example.com>" in msg
