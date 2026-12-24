"""A newcomer's machine for tests/test_first_run_e2e.py: an empty HOME and a PATH with one fake AI tool.

`install.sh` runs for real; its `uv` "installs" a `koi` that is this checkout. No network, no Docker, no real AI CLI.
"""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from koi import config as config_mod
from koi.engine import Engine

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures"
FAKES = {"claude": FIXTURES / "fake_claude" / "claude", "codex": FIXTURES / "fake_codex" / "codex"}
SYSTEM_TOOLS = ("bash", "cat", "chmod", "cp", "date", "dirname", "env", "git", "grep", "ln", "mkdir", "printf", "rm",
                "sed", "sh", "sort", "tail", "uname")


def _shim(path, body):
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)


class Newcomer:
    """`tool` is the only AI tool on PATH (None: none at all). `said` collects everything koi printed."""

    def __init__(self, base, tool=None):
        self.home, self.bin, self.repo = base / "home", base / "bin", base / "habits"
        self.said = ""
        for d in (self.home, self.bin, self.repo):
            d.mkdir()
        for name in SYSTEM_TOOLS:
            found = shutil.which(name)
            if found:
                (self.bin / name).symlink_to(found)
        python = f'exec "{sys.executable}" "$@"\n'
        _shim(self.bin / "python3", python)
        _shim(base / "koi", f'PYTHONPATH="{ROOT / "src"}" exec "{sys.executable}" -m koi "$@"\n')
        _shim(self.bin / "uv", f'mkdir -p "$HOME/.local/bin"\ncp "{base / "koi"}" "$HOME/.local/bin/koi"\n')
        if tool:
            (self.bin / tool).symlink_to(FAKES[tool])
        self.env = {"HOME": str(self.home), "PATH": f"{self.home}/.local/bin{os.pathsep}{self.bin}", "TZ": "UTC",
                    **{k: v for k, v in os.environ.items() if k.startswith("GIT_")}}  # the identity of conftest.py
        self._new_repo(base / "origin.git")

    def _new_repo(self, origin):
        """A small repository with a remote on the same disk."""
        self.git("init", "-q", "--bare", "-b", "main", str(origin))
        self.git("init", "-q", "-b", "main")
        (self.repo / "README.md").write_text("habits\n")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "init")
        self.git("remote", "add", "origin", str(origin))
        self.git("push", "-q", "-u", "origin", "main")

    def git(self, *args):
        return self._run(["git", *args]).stdout.strip()

    def _run(self, cmd, env=None, ok=True):
        """Without a terminal, so nothing can ask."""
        r = subprocess.run(cmd, cwd=self.repo, env={**self.env, **(env or {})}, capture_output=True, text=True,
                           timeout=60, stdin=subprocess.DEVNULL, start_new_session=True)
        assert not ok or r.returncode == 0, f"{cmd}\n{r.stdout}\n{r.stderr}"
        return r

    def _say(self, r):
        self.said += r.stdout + r.stderr
        return r.stdout + r.stderr

    def install(self, tool):
        return self._say(self._run(["sh", str(ROOT / "install.sh")],
                                   {"KOI_TOOLS": tool, "KOI_VERSION": "0.0.1"}))  # a version: no `git ls-remote`

    def koi(self, *args, ok=True):
        return self._say(self._run(["koi", *args], ok=ok))

    def log_in(self, tool):
        """What `claude setup-token` plus pasting, or `codex login`, leaves behind."""
        if tool == "codex":
            auth = self.home / ".codex" / "auth.json"
            auth.parent.mkdir()
            auth.write_text("{}")
        else:
            secrets = self.home / ".koi" / "config" / "secrets.env"
            before, line, after = secrets.read_text().partition("\nCLAUDE_CODE_OAUTH_TOKEN=")
            assert line, "nowhere to paste the token"
            secrets.write_text(f"{before}{line}fake-token{after}")

    def work_until_done(self, monkeypatch, ticket_id, timeout=40.0):
        """Tick the real engine, with its own runner and budget, until the ticket is done; returns the engine."""
        for name, value in self.env.items():
            monkeypatch.setenv(name, value)
        engine = Engine(config_mod.load("habits"))
        end = time.monotonic() + timeout
        try:
            while (status := engine.board.get(ticket_id).status) != "done":
                events = [e["message"] for e in engine.store.events(30)]
                assert status != "needs_human" and time.monotonic() < end, (status, events)
                engine.tick()
                time.sleep(0.05)
        finally:
            for run in engine.store.active_runs():
                engine.runner.stop(run["handle"])
            engine.stop_background()
        return engine
