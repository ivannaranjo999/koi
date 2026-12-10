"""A plain shell command as an executor (no AI): a linter, the test suite. Exit 0 = pass, anything else = fail.

The command comes from the workflow stage (`tool: command`, `command: "..."`). It runs in `repo/` inside the
same sandbox as an agent run, with the secrets the runner already passes and nothing extra. koi bills nothing
for it and does not consult the budget gate."""

from __future__ import annotations

import json
import shlex
from pathlib import Path

from koi.executors import Needs, Usage, register

TAIL_LINES = 40  # lines of output in the handoff
TAIL_BYTES = 64 * 1024  # how much of the end of stdout.log is ever read
LINE_CHARS = 400


def _tail(path: Path) -> list[str]:
    try:
        with path.open("rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - TAIL_BYTES))
            data = f.read()
    except OSError:
        return []
    lines = data.decode(errors="replace").splitlines()
    return [ln[:LINE_CHARS] for ln in lines[-TAIL_LINES:]]


class CommandExecutor:
    name = "command"
    stage_only = True
    needs = Needs(binary="bash", env=(), billing="none")

    def script(self, spec, root: str) -> str:
        q = shlex.quote
        command = spec.command or "false"
        return (f"printf '%s\\n' {q(command)} > {q(root + '/out/command.txt')}\n"
                f"bash -c {q(command)} > {q(root + '/out/stdout.log')} 2>&1\n")

    def finish(self, spec) -> None:
        """Write out/handoff.md and out/result.json from the exit code and the output tail."""
        out = spec.workdir / "out"
        try:
            code = int((out / "exit_code").read_text().strip())
        except (OSError, ValueError):
            return  # no exit code: the run was lost; the engine treats it like any lost run
        try:
            command = (out / "command.txt").read_text().strip()
        except OSError:
            command = spec.command or ""
        command = " ".join(command.split())  # one line, so the handoff stays short
        tail = _tail(out / "stdout.log")
        passed = code == 0
        head = [f"# {spec.ticket_id} · command", "## Result", f"- command: `{command[:LINE_CHARS]}`",
                f"- exit code: {code} ({'pass' if passed else 'fail'})", "## Output (tail)"]
        keep = max(1, 40 - len(head) - 2)
        body = tail[-keep:] or ["(no output)"]
        (out / "handoff.md").write_text("\n".join(head + ["```"] + body + ["```"]) + "\n")
        result = {"status": "success", "verdict": "pass" if passed else "fail",
                  "summary": f"`{command[:80]}` exited {code}", "tests": f"exit {code}"}
        (out / "result.json").write_text(json.dumps(result))

    def parse_usage(self, workdir: Path) -> Usage | None:
        return Usage(is_error=False, subtype="success", text="")  # no model, no cost


register(CommandExecutor())
