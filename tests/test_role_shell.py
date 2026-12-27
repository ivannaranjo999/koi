"""Shell rules of roles without the whole shell, and the doctor warning about runs that keep hitting limits."""

import json

from koi import friction_doctor, role_shell
from koi.config import DEFAULT_ROLES
from koi.prompts import user_prompt
from koi.store import Store
from koi.workflow import preset


def test_verify_command_becomes_rules_for_any_project():
    assert role_shell.verify_rules("PYTHONPATH=src python3 -m pytest -q") == [
        "Bash(PYTHONPATH=src python3 -m pytest -q:*)", "Bash(python3 -m pytest -q:*)"]
    assert role_shell.verify_rules("npm test && npm run check") == ["Bash(npm test:*)", "Bash(npm run check:*)"]
    assert role_shell.verify_rules("cd app && make test | tee log; $(evil)") == []
    assert role_shell.verify_rules(None) == []


def test_only_the_default_reviewer_gets_the_test_command():
    default = DEFAULT_ROLES["reviewer"].tools
    assert role_shell.tools_for("reviewer", default, None, "npm test")[-1] == "Bash(npm test:*)"
    assert "Bash(npm test:*)" not in default  # the shared default is not changed
    assert role_shell.tools_for("reviewer", ["Read"], None, "npm test") == ["Read"]
    assert role_shell.tools_for("reviewer", default, ["Read"], "npm test") == ["Read"]
    assert role_shell.tools_for("architect", DEFAULT_ROLES["architect"].tools, None, "npm test") == DEFAULT_ROLES["architect"].tools


def test_prompt_lists_commands_only_without_the_whole_shell():
    assert role_shell.allowed_commands(["Read", "Bash"]) is None and role_shell.allowed_commands(["Read"]) is None
    cmds = role_shell.allowed_commands(["Read", "Bash(cat:*)", "Bash(npm test:*)"])
    assert cmds == ["cat", "npm test"]
    args = ("reviewer", "T-1", "/work", [], False, "b", True)
    assert "`cat`, `npm test`" in user_prompt(*args, commands=cmds)
    assert user_prompt(*args, commands=None) == user_prompt(*args)


def test_default_review_uses_the_learned_turn_cap():
    review = next(s for s in preset("default").stages if s.id == "review")
    assert review.max_turns is None


def _run(store, tmp_path, n, denied, outcome):
    wd = tmp_path / str(n)
    (wd / "out").mkdir(parents=True)
    (wd / "out" / "stream.jsonl").write_text(
        '{"type": "assistant"}\n' + json.dumps({"type": "result", "permission_denials": [{}] * denied}) + "\n")
    rid = store.add_run("T-1", "reviewer", "haiku")
    store.update_run(rid, status="finished", outcome=outcome, workdir=str(wd), num_turns=11)


def test_doctor_warns_about_runs_that_keep_hitting_limits(cfg, tmp_path):
    store = Store(cfg.db_path)
    for i in range(4):
        _run(store, tmp_path, i, 5, "max_turns_continue")
    assert friction_doctor.check_friction(cfg) == []  # too few runs
    _run(store, tmp_path, 4, 5, "max_turns_continue")
    [check] = friction_doctor.check_friction(cfg)
    assert check.name == "runs reviewer" and not check.ok and not check.required
    assert "5 of 5 ran out of turns" in check.detail and "3+ commands refused" in check.detail
    for i in range(5, 15):
        _run(store, tmp_path, i, 0, "success")
    assert friction_doctor.check_friction(cfg) == []  # only the latest runs count
