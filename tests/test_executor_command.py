"""The `command` executor: a stage that runs a shell command (no AI). Exit 0 = pass, else on_fail."""

import subprocess

import pytest

from koi import executors, workflow as w
from koi.runners import RunSpec, write_script
from test_engine import FixedBudget, make_engine  # noqa: F401


class ShellRunner:
    """Really runs the generated ctx/run.sh (bash) in the run's workdir."""
    kind = "shell"

    def __init__(self):
        self.started = []

    def agent_root(self, spec):
        return str(spec.workdir)

    def start(self, spec):
        self.started.append(spec)
        write_script(spec, str(spec.workdir))
        subprocess.run(["bash", str(spec.workdir / "ctx" / "run.sh")], check=False)
        return f"shell:{spec.run_id}"

    def poll(self, handle, workdir):
        from koi.runners import RunState
        return RunState(False, 0)

    def stop(self, handle): ...
    def cleanup(self, handle): ...
    def run_command(self, repo, command, timeout_s):
        return 0, "ok"


class ExplodingBudget(FixedBudget):
    def gate(self, fresh=False):
        raise AssertionError("budget gate consulted")


def run_ticks(e):
    e.tick()  # schedule: starts the run (the shell runner finishes it at once)
    e.tick()  # check_runs: finishes it


def engine_with_stage(cfg, command, **stage):
    cfg.workflow = w.Workflow([
        w.Stage("backlog", roles=["planner"], on_pass="check"),
        w.Stage("check", tool="command", command=command, on_pass="after", on_fail="broken", **stage),
        w.Stage("after", kind="human", on_pass="done"),
        w.Stage("broken", kind="human", on_pass="done"),
        w.Stage("done", kind="automatic", on_pass="done"),
    ])
    assert w.validate(cfg.workflow) == []
    e = make_engine(cfg, lambda role, spec: None, budget=ExplodingBudget())
    e.runner = ShellRunner()
    t = e.board.create("Lint it")
    e.board.update(t.id, status="check")
    return e, t


@pytest.mark.parametrize("command,target,code", [("echo hi; true", "after", 0), ("echo oops; exit 3", "broken", 3)])
def test_exit_code_picks_on_pass_or_on_fail(cfg, command, target, code):
    e, t = engine_with_stage(cfg, command)
    run_ticks(e)
    assert e.board.get(t.id).status == target
    run = e.store.runs(t.id)[0]
    assert run["tool"] == "command" and run["cost_usd"] == 0
    out = e.runner.started[0].workdir / "out"
    assert (out / "exit_code").read_text().strip() == str(code)
    handoff = (out / "handoff.md").read_text()
    assert f"exit code: {code}" in handoff


def test_a_command_cut_while_it_started_is_ended_without_an_error(cfg):
    e, t = engine_with_stage(cfg, "echo hi")
    e.tick()
    run = e.store.active_runs()[0]
    e.store.update_run(run["id"], handle=None)  # koi was killed before it saved the handle (T-517)
    e.check_runs()
    row = e.store.run(run["id"])
    assert (row["status"], row["outcome"], row["cost_usd"]) == ("interrupted", "host_restart", 0)
    assert e.store.events_of_kind("executor_error") == []


def test_output_tail_is_capped_and_handoff_short(cfg):
    e, t = engine_with_stage(cfg, "seq 1 5000; printf 'y%.0s' $(seq 1 2000); echo")
    run_ticks(e)
    out = e.runner.started[0].workdir / "out"
    lines = (out / "handoff.md").read_text().splitlines()
    assert len(lines) <= 40
    assert "5000" in "\n".join(lines) and "\n".join(lines).count("y") <= 410
    assert (out / "stdout.log").exists()


def test_multiline_command_stays_one_line_in_handoff(cfg):
    e, t = engine_with_stage(cfg, "echo a\necho b")
    run_ticks(e)
    handoff = (e.runner.started[0].workdir / "out" / "handoff.md").read_text()
    assert "`echo a echo b`" in handoff


def test_command_runs_in_repo_without_secrets(cfg, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sekrit")
    e, t = engine_with_stage(cfg, "test -d .git -o -f .git && test ! -e ctx")
    run_ticks(e)
    assert e.runner.started[0].secret_env == []
    assert e.board.get(t.id).status == "after"


def test_validation(cfg):
    wf = w.Workflow([w.Stage("a", tool="command", on_pass="done"), w.Stage("done", kind="automatic")])
    assert any("needs a command" in m for m in w.validate(wf))
    wf = w.Workflow([w.Stage("a", roles=["programmer"], command="ls", on_pass="done"),
                     w.Stage("done", kind="automatic")])
    assert any("only used with tool" in m for m in w.validate(wf))
    parsed = w.parse_workflow([{"id": "a", "tool": "command", "command": "make lint"}, {"id": "done", "kind": "automatic"}])
    assert parsed.get("a").command == "make lint" and w.validate(parsed) == []


def test_command_is_not_a_project_tool(tmp_path):
    assert "command" in executors.names() and "command" not in executors.project_names()
