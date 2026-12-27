"""Shell rules of roles without the whole shell, and the doctor warning about runs that keep hitting limits."""

import json

import re
from fnmatch import fnmatchcase

import pytest

from koi import friction_doctor, role_shell
from koi.config import DEFAULT_ROLES
from koi.prompts import user_prompt
from koi.store import Store
from koi.workflow import preset

import shell_rule_cases as cases
from engine_helpers import happy_agent, make_engine, run_until_quiet


def test_verify_command_becomes_rules_for_any_project():
    assert role_shell.verify_rules("PYTHONPATH=src python3 -m pytest -q") == [
        "Bash(PYTHONPATH=src python3 -m pytest -q:*)", "Bash(python3 -m pytest -q:*)",
        *(f"Bash(PYTHONPATH=src timeout {n} python3 -m pytest -q:*)" for n in role_shell.TIMEOUTS)]
    assert role_shell.verify_rules("npm test && npm run check") == ["Bash(npm test:*)", "Bash(npm run check:*)"]
    assert role_shell.verify_rules("cd app && make test | tee log; $(evil)") == []
    assert role_shell.verify_rules(None) == []


def test_only_the_default_reviewer_gets_the_test_command():
    default = DEFAULT_ROLES["reviewer"].tools
    assert role_shell.tools_for("reviewer", default, None, "npm test")[-1] == "Bash(npm test:*)"
    assert "Bash(npm test:*)" not in default  # the shared default is not changed
    assert role_shell.tools_for("reviewer", ["Read"], None, "npm test") == ["Read"]
    assert role_shell.tools_for("reviewer", default, ["Read"], "npm test") == ["Read"]
    assert "Bash(npm test:*)" not in role_shell.tools_for("planner", DEFAULT_ROLES["planner"].tools, None, "npm test")


ROOT = "/work"


def allowed_by_rule(tools, command):
    """The CLI's reading of the rules: every part of the line needs one, and a redirect one for its file."""
    rules = [m[1] for t in tools if (m := re.fullmatch(r"Bash\((.+):\*\)", t))]
    edits = [m[1] for t in tools if (m := re.fullmatch(r"Edit\(/(.+)\)", t))]
    command = command.replace("2>&1", "")
    if any(".." in f or not any(fnmatchcase(f, e) for e in edits) for f in re.findall(r">\s*(\S+)", command)):
        return False
    parts = [p.strip() for p in re.split(r"&&|\|\||[;|]", command)]
    return all(any(p == r or p.startswith(r + " ") for r in rules) for p in parts)


def default_tools(role):
    return role_shell.tools_for(role, DEFAULT_ROLES[role].tools, None, cases.VERIFY, ROOT)


@pytest.mark.parametrize("command", cases.BY_RULE)
def test_harmless_variants_have_a_rule(command):
    assert allowed_by_rule(default_tools("reviewer"), command.format(root=ROOT))


@pytest.mark.parametrize("command", [*cases.REFUSED, *cases.LEFT_OUT])
def test_no_rule_allows_what_writes_or_starts_something(command):
    for role in ("reviewer", "planner", "architect"):
        assert not allowed_by_rule(default_tools(role), command.format(root=ROOT))


def test_every_limited_default_role_gets_the_rules_of_its_folders():
    for role in ("reviewer", "planner", "architect"):
        tools = default_tools(role)
        assert not {"Bash", "Edit", "Write"} & set(tools) and tools.count("Edit(//work/out/**)") == 1
        plain = [t for t in tools if t.startswith("Bash(git ") and " -C " not in t]
        assert {t.replace("Bash(git ", "Bash(git -C /work/repo ") for t in plain} <= set(tools)
    for role in ("builder", "resolver"):
        assert default_tools(role) == DEFAULT_ROLES[role].tools


def test_a_run_gets_the_rules_of_its_own_folder(cfg):
    seen = {}

    def script(role, spec):
        seen[role] = (spec.tools, (spec.workdir / "ctx" / "prompt.md").read_text(), spec.workdir)
        happy_agent(role, spec)

    cfg.git.verify_command = cases.VERIFY
    engine = make_engine(cfg, script)
    engine.board.create("Add feature")
    run_until_quiet(engine)
    tools, prompt, workdir = seen["reviewer"]
    assert f"Bash(git -C {workdir}/repo status:*)" in tools and f"Edit(/{workdir}/out/**)" in tools
    assert f"`{cases.VERIFY}`" in prompt and "timeout 600" not in prompt
    assert seen["builder"][0] == DEFAULT_ROLES["builder"].tools and "Shell commands you may run" not in seen["builder"][1]


def test_a_folder_that_a_rule_could_misread_gets_no_rules():
    tools = DEFAULT_ROLES["reviewer"].tools
    for root in (None, "", "/a b", "/a*", "/a:b", "/a(b)", "relative"):
        assert role_shell.folder_rules(tools, root) == []
        assert "Write" in role_shell.tools_for("reviewer", tools, None, None, root)  # or it could not write its result
    assert "Edit(//home/me/.koi/runs/7/out/**)" in role_shell.folder_rules(tools, "/home/me/.koi/runs/7")


def test_a_run_folder_behind_a_symlink_gets_the_rules_for_both_paths(tmp_path):
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to("real")
    tools = role_shell.tools_for("reviewer", DEFAULT_ROLES["reviewer"].tools, None, None, str(tmp_path / "link"))
    for name in ("link", "real"):
        assert f"Edit(/{tmp_path / name}/out/**)" in tools and f"Bash(git -C {tmp_path / name}/repo log:*)" in tools
    (tmp_path / "a b").mkdir()
    (tmp_path / "odd").symlink_to("a b")
    assert role_shell.folder_rules(tools, str(tmp_path / "odd")) == []


def test_prompt_lists_commands_only_without_the_whole_shell():
    assert role_shell.allowed_commands(["Read", "Bash"]) is None and role_shell.allowed_commands(["Read"]) is None
    cmds = role_shell.allowed_commands(["Read", "Bash(cat:*)", "Bash(npm test:*)"])
    assert cmds == ["cat", "npm test"]
    args = ("reviewer", "T-1", "/work", [], False, "b", True)
    assert "`cat`, `npm test`" in user_prompt(*args, commands=cmds)
    assert user_prompt(*args, commands=None) == user_prompt(*args)


def test_the_prompt_names_each_command_once():
    cmds = role_shell.allowed_commands(default_tools("reviewer"))
    assert cmds[-3:] == ["git ls-files", cases.VERIFY, cases.VERIFY.split(" ", 1)[1]]
    assert not any("timeout" in c or " -C " in c for c in cmds)
    line = role_shell.prompt_line(cmds)
    assert "no `cd`, no `git -C`" in line and "Write tool" in line
    # a rule a person wrote stays in the list when the plain command is not allowed
    assert role_shell.allowed_commands(["Bash(git -C /srv log:*)", "Bash(timeout 5 x:*)"]) == ["git -C /srv log", "timeout 5 x"]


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
