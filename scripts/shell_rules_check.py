#!/usr/bin/env python3
"""Ask the installed Claude Code which commands the shell rules of `koi.role_shell` allow.

    PYTHONPATH=src python3 scripts/shell_rules_check.py

Costs nothing and needs no login: the CLI talks to a small server in this process, which answers with the commands of
`tests/shell_rule_cases.py`. They run in a throwaway repository. Run it after a change to the rules, and when a new
Claude Code version refuses commands that used to work. Prints each surprise; exit code 1 when there is one."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(HERE / "src"), str(HERE / "tests")]

from koi import role_shell  # noqa: E402
from koi.role_defaults import DEFAULT_ROLES  # noqa: E402

import shell_rule_cases as cases  # noqa: E402

Call = tuple[str, dict]  # tool name, input


def _events(blocks: list[dict], stop: str) -> bytes:
    """One assistant message as the API streams it."""
    usage = {"input_tokens": 1, "output_tokens": 1}
    out = [{"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "model": "claude", "content": [],
                                                 "stop_reason": None, "stop_sequence": None, "usage": usage}}]
    for i, b in enumerate(blocks):
        tool = b["type"] == "tool_use"
        delta = {"type": "input_json_delta", "partial_json": json.dumps(b["input"])} if tool else {"type": "text_delta", "text": b["text"]}
        out += [{"type": "content_block_start", "index": i, "content_block": {**b, "input": {}} if tool else {"type": "text", "text": ""}},
                {"type": "content_block_delta", "index": i, "delta": delta}, {"type": "content_block_stop", "index": i}]
    out += [{"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": usage}, {"type": "message_stop"}]
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in out).encode()


def _server(calls: list[Call]) -> ThreadingHTTPServer:
    asked = [{"type": "tool_use", "id": f"t{i}", "name": name, "input": args} for i, (name, args) in enumerate(calls)]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:
            pass

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
            answered = "tool_result" in json.dumps(body.get("messages"))
            first = body.get("tools") and not answered
            out = _events(asked, "tool_use") if first else _events([{"type": "text", "text": "done"}], "end_turn")
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("content-length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def refused(root: Path, tools: list[str], calls: list[Call]) -> list[bool]:
    """For each call whether the CLI refused it, with the folders and flags of a run."""
    server = _server(calls)
    env = {"HOME": str(root / "home"), "PATH": os.environ["PATH"], "ANTHROPIC_API_KEY": "none",
           "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{server.server_port}", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}
    for folder in ("repo", "ctx", "out/brain", "home"):
        (root / folder).mkdir(parents=True)
    (root / "repo/a.txt").write_text("a\n")
    (root / "repo/s.sh").write_text("true\n")
    (root / "out/brain/n.md").write_text("old\n")
    for args in (["init", "-q"], ["add", "."], ["-c", "user.name=koi", "-c", "user.email=koi@localhost", "commit", "-qm", "x"]):
        subprocess.run(["git", *args], cwd=root / "repo", env=env, check=True)
    try:
        done = subprocess.run(
            ["claude", "-p", "--model", "haiku", "--max-turns", "3", "--output-format", "stream-json", "--verbose", "--strict-mcp-config",
             "--setting-sources", "project", "--add-dir", str(root / "ctx"), str(root / "out"), "--allowedTools", *tools],
            input="go", cwd=root / "repo", env=env, capture_output=True, text=True, timeout=300)
    finally:
        server.shutdown()
    events = [json.loads(x) for x in done.stdout.splitlines() if x.startswith("{")]
    end = next((e for e in events if e.get("type") == "result"), None)
    ran = {b.get("tool_use_id") for e in events if e.get("type") == "user" for b in e["message"]["content"] if isinstance(b, dict)}
    if end is None or not {f"t{i}" for i in range(len(calls))} <= ran:
        raise SystemExit(f"claude did not answer every call: {done.stderr[-500:] or done.stdout[-500:]}")
    denied = {d["tool_use_id"] for d in end.get("permission_denials") or []}
    return [f"t{i}" in denied for i in range(len(calls))]


def check(role: str) -> int:
    """Print what differs from the table for one role; the number of surprises."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        tools = role_shell.tools_for(role, DEFAULT_ROLES[role].tools, None, cases.VERIFY, str(root))
        tests = [] if role == "reviewer" else [c for c in (*cases.BY_RULE, *cases.BY_CLI) if "pytest" in c]
        allowed = [c for c in (*cases.BY_RULE, *cases.BY_CLI) if c not in tests]
        if role != "reviewer":  # `show` and `log` only: the CLI allows plain reading, but not with -C
            allowed = [c for c in allowed if not c.startswith(("git -C {root}/repo status", "git -C {root}/repo diff"))]
        denied = [*cases.LEFT_OUT, *cases.REFUSED, *tests]
        want = [*((c, False) for c in allowed), *((c, True) for c in denied)]
        calls: list[Call] = [("Bash", {"command": c.format(root=root), "description": "x"}) for c, _ in want]
        calls += [("Read", {"file_path": f"{root}/out/brain/n.md"}), ("Read", {"file_path": f"{root}/repo/a.txt"}),
                  ("Edit", {"file_path": f"{root}/out/brain/n.md", "old_string": "old", "new_string": "new"}),
                  ("Edit", {"file_path": f"{root}/repo/a.txt", "old_string": "a", "new_string": "b"})]
        want += [("Read out/", False), ("Read repo/", False), ("Edit out/", False), ("Edit repo/", True)]
        for path, no in cases.WRITE_TOOL.items():
            calls.append(("Write", {"file_path": path.format(root=root), "content": "x"}))
            want.append((f"Write {path}", no))
        got = refused(root, tools, calls)
        wrong = [(c, g) for (c, w), g in zip(want, got) if w != g]
        for command, was in wrong:
            print(f"! {role}: {'refused' if was else 'allowed'}, expected the opposite: {command}")
        print(f"{role}: {len(want)} calls, {got.count(False)} allowed, {got.count(True)} refused, {len(wrong)} surprises")
        return len(wrong)


if __name__ == "__main__":
    print(subprocess.run(["claude", "--version"], capture_output=True, text=True).stdout.strip())
    sys.exit(1 if sum(check(r) for r in ("reviewer", "planner", "architect")) else 0)
