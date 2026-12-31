"""Hotfix lane end to end: branch from main, merge into main, patch tag, main merged back into dev."""

import json

import pytest

from conftest import git
from koi import cli, prompts
from koi.board import Board
from test_autonomy import _with_remote
from test_engine import happy_agent, make_engine, run_until_quiet
from test_release import _commit, _dev_setup


def _released(cfg, tmp_path):
    """main tagged v0.1.0, dev equal to main, one more unreleased commit on dev."""
    remote = _dev_setup(cfg, tmp_path, "- Add f.py\n")
    e = make_engine(cfg, happy_agent)
    assert e.release_text() == "released v0.1.0"
    git("checkout", "-q", "dev", cwd=cfg.repo)
    _commit(cfg.repo, {"g.py": "g = 1\n"}, "T-90: g")
    git("push", "-q", "origin", "dev", cwd=cfg.repo)
    return remote, e


def test_hotfix_lane_end_to_end(cfg, tmp_path):
    remote, e = _released(cfg, tmp_path)
    e.store.set("unreleased_tickets", json.dumps(["T-90"]))
    t = e.board.create("Fix crash", hotfix=True)
    run_until_quiet(e, 40)
    t = e.board.get(t.id)
    assert t.status == "done" and t.meta["released"] == "v0.1.1"
    # merged into main, tagged as the next patch, one release commit
    assert git("cat-file", "-t", "v0.1.1", cwd=remote) == "tag"
    files = git("ls-tree", "--name-only", "v0.1.1", cwd=remote).split()
    assert "feature.py" in files and "g.py" not in files  # branched from main, not dev
    log = git("show", "v0.1.1:CHANGELOG.md", cwd=remote)
    assert "## v0.1.1" in log and "Fix crash (" + t.id + ")" in log
    assert git("log", "-1", "--format=%s", "v0.1.1", cwd=remote) == "Release v0.1.1"
    # main merged back into dev
    git("fetch", "-q", "origin", cwd=cfg.repo)
    git("merge-base", "--is-ancestor", "v0.1.1", "origin/dev", cwd=cfg.repo)  # raises if not an ancestor
    assert "g.py" in git("ls-tree", "--name-only", "origin/dev", cwd=cfg.repo).split()
    # the hotfix is not in the pending normal release
    assert t.id not in e._unreleased_ids() and "T-90" in e._unreleased_ids()


def test_hotfix_branches_from_main(cfg, tmp_path):
    _released(cfg, tmp_path)
    e = make_engine(cfg, happy_agent)
    hot = e.board.create("Fix crash", hotfix=True, status="planned", role="programmer")
    assert e._base_ref(hot).endswith("main")
    assert e._base_ref(e.board.create("x")).endswith("dev")


def test_hotfix_conflict_handoff_asks_for_related_tests(cfg, tmp_path):
    _, e = _released(cfg, tmp_path)

    def agent(role, spec):  # main gets its own feature.py while the hotfix is being built
        if role == "builder" and git("ls-tree", "--name-only", "origin/main", "feature.py", cwd=cfg.repo) == "":
            git("fetch", "-q", "origin", cwd=cfg.repo)
            git("checkout", "-q", "-B", "main", "origin/main", cwd=cfg.repo)
            _commit(cfg.repo, {"feature.py": "main side\n"}, "T-91: feature.py on main")
            git("push", "-q", "origin", "main", cwd=cfg.repo)
            git("checkout", "-q", "dev", cwd=cfg.repo)
        happy_agent(role, spec)

    e = make_engine(cfg, agent)
    t = e.board.create("Fix crash", hotfix=True)
    run_until_quiet(e, 30)
    text = "".join(h.read_text() for h in e.board.handoffs(t.id))
    assert f"run {prompts.RELATED_TESTS} and commit" in text


@pytest.mark.usefixtures("manual_release")
def test_single_branch_hotfix_is_a_normal_ticket(cfg, tmp_path):
    _with_remote(cfg, tmp_path)
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Fix", hotfix=True)
    assert not e._hotfix_lane(t)
    run_until_quiet(e)
    assert e.board.get(t.id).status == "done"
    assert git("tag", "--list", cwd=cfg.repo) == ""


def test_merge_back_conflict_is_a_human_action(cfg, tmp_path):
    remote, e = _released(cfg, tmp_path)
    # dev changes feature.py; the hotfix creates it on main
    _commit(cfg.repo, {"feature.py": "dev side\n"}, "T-3: feature.py on dev")
    git("push", "-q", "origin", "dev", cwd=cfg.repo)
    t = e.board.create("Fix crash", hotfix=True)
    run_until_quiet(e, 30)
    t = e.board.get(t.id)
    assert t.status == "done" and t.meta["released"] == "v0.1.1"
    assert git("cat-file", "-t", "v0.1.1", cwd=remote) == "tag"  # the release stands
    acts = [a for a in t.meta["human_actions"] if a["status"] == "open"]
    assert len(acts) == 1 and "feature.py" in acts[0]["why"] and acts[0]["blocking"] is False
    # dev untouched and not half-merged
    assert git("log", "-1", "--format=%s", "origin/dev", cwd=cfg.repo) == "T-3: feature.py on dev"


def test_cli_idea_hotfix(cfg, monkeypatch, capsys):
    from koi.board import Board as B
    monkeypatch.setattr(cli, "_cfg", lambda a: cfg)
    assert cli.main(["idea", "Fix", "it", "--hotfix"]) == 0
    t = B(cfg.board_dir).tickets()[0]
    assert t.hotfix is True
    assert cli.main(["idea", "Fix", "it", "--role", "programmer"]) == 0
    assert B(cfg.board_dir).tickets()[-1].hotfix is False


def test_split_children_carry_hotfix(cfg):
    def agent(role, spec, verdicts=None):
        if role == "builder":
            d = spec.workdir / "out" / "tickets"
            d.mkdir(parents=True, exist_ok=True)
            (d / "01-a.md").write_text("---\ntitle: part a\nhotfix: true\nrole: programmer\n---\n## Goal\na\n")
            (d / "02-b.md").write_text("---\ntitle: part b\nrole: programmer\n---\n## Goal\nb\n")
            from conftest import write_result
            write_result(spec, {"status": "success", "summary": "split"}, "# split\n")
        else:
            happy_agent(role, spec, verdicts)

    e = make_engine(cfg, agent)
    e.board.create("Big")
    run_until_quiet(e)
    kids = {t.title: t for t in e.board.tickets() if t.meta.get("parent")}
    assert kids["part a"].hotfix is True and kids["part b"].hotfix is False
