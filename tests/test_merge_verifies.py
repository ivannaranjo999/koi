"""What lands on the work branch was tested as it lands: the verify command runs in every merge (T-553)."""

import pytest

from conftest import git, settle
from test_conflicts import _commit, _replace, _scenario, resolving_agent
from test_merge_queue import _engine, _ready, _ticket

VERIFY = "make test"


def _watch(e, code=0):
    """Record the tree of every verify; it ends with `code`."""
    seen = []

    def run(ws, command, timeout_s, name=None, cpus=None):
        seen.append((command, git("rev-parse", "HEAD^{tree}", cwd=ws), sorted(p.name for p in ws.glob("*.py"))))
        return code, "1 failed" if code else "ok"

    e.runner.run_command = run
    return seen


def _landed(cfg):
    return git("rev-parse", f"{cfg.git.work_branch}^{{tree}}", cwd=cfg.repo)


@pytest.mark.parametrize("code, status", [(0, "done"), (1, "in_progress")])
def test_the_verify_command_decides(cfg, code, status):
    e, _ = _engine(cfg)
    seen, before, tid = _watch(e, code), _landed(cfg), _ticket(e)
    _ready(e, tid)
    settle(e)
    assert {s[0] for s in seen} == {VERIFY} and e.board.get(tid).status == status
    assert _landed(cfg) == (seen[-1][1] if code == 0 else before)


def test_a_leftover_result_of_an_older_koi_skips_nothing(cfg):
    e, _ = _engine(cfg)
    seen, tid = _watch(e), _ticket(e)
    tree = git("rev-parse", f"koi/{tid}^{{tree}}", cwd=cfg.repo)
    e.store.set(f"check_result:{tid}", f'{{"tree": "{tree}", "cmd": "{VERIFY}", "n": 1, "covers": ["{VERIFY}"]}}')
    _ready(e, tid)
    settle(e)
    assert len(seen) == 1 and e.board.get(tid).status == "done"


def test_a_rebased_branch_is_verified_again(cfg):
    """The first merge fails, the branch is rebased onto a base that moved: the new code is tested before it lands."""
    e, _ = _engine(cfg)
    red, tid = _watch(e, 1), _ticket(e)
    _ready(e, tid)
    settle(e)
    assert red and e.board.get(tid).status == "in_progress"
    back = git("rev-parse", "--abbrev-ref", "HEAD", cwd=cfg.repo)
    git("checkout", "-q", cfg.git.work_branch, cwd=cfg.repo)
    _commit(cfg.repo, {"landed.py": "y = 2\n"}, "somebody else")
    git("rebase", "-q", cfg.git.work_branch, f"koi/{tid}", cwd=cfg.repo)
    git("checkout", "-q", back, cwd=cfg.repo)
    seen = _watch(e)
    _ready(e, tid)
    settle(e)
    assert [s[0] for s in seen] == [VERIFY] and {"landed.py", f"{tid}.py"} <= set(seen[0][2])
    assert e.board.get(tid).status == "done" and _landed(cfg) == seen[0][1]


def test_a_ships_with_group_is_verified_as_one(cfg):
    e, _ = _engine(cfg)
    seen, a = _watch(e), _ticket(e)
    b = _ticket(e, ships_with=[a])
    assert not _ready(e, a) and seen == []  # waits for its partner
    _ready(e, b)
    settle(e)
    assert len(seen) == 1 and {f"{a}.py", f"{b}.py"} <= set(seen[0][2])
    assert [e.board.get(t).status for t in (a, b)] == ["done", "done"] and _landed(cfg) == seen[0][1]


def test_code_of_the_resolver_is_verified(cfg, tmp_path):
    cfg.git.verify_command = VERIFY
    e, t, remote = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")},
                             {"app.py": _replace(1, "feature\n")})
    seen = _watch(e)
    e.merge(t)
    settle(e)
    assert seen == []  # the resolver works; nothing to test yet
    e.check_runs()
    settle(e)
    settle(e)
    assert [s[0] for s in seen] == [VERIFY] and e.board.get(t.id).status == "done"
    assert git("rev-parse", "main^{tree}", cwd=remote) == seen[0][1]
