"""A newcomer with only one AI tool, from install.sh to a done ticket: real installer, CLI, engine and `run.sh`."""

import json
import re
import shutil
from pathlib import Path

import pytest

from koi import config as config_mod

from first_run_helpers import Newcomer

pytestmark = pytest.mark.skipif(not all(map(shutil.which, ("sh", "bash", "git"))), reason="needs sh, bash and git")

LOGIN = {"claude": "Run `claude setup-token`", "codex": "run `codex login`"}


def _seen(run, tool):
    """What the fake CLI recorded about its own call."""
    return json.loads((Path(run["workdir"]) / "out" / f"fake-{tool}.json").read_text())


@pytest.mark.parametrize("tool", ["codex", "claude"])
def test_from_install_to_a_done_ticket(tool, tmp_path, monkeypatch, capfd):
    me = Newcomer(tmp_path, tool)

    assert f"AI tool for new projects: {tool}" in me.install(tool)
    assert (me.home / ".koi/config/secrets.env").stat().st_mode & 0o777 == 0o600  # the login step names it
    assert "new_project_tool" in (me.home / ".koi/config/koi.yaml").read_text()

    out = me.koi("init", "--yes", "--tool", tool, "--runner", "local", "--auto-merge")
    assert LOGIN[tool] in out[out.index("NEXT STEPS"):]
    assert "credential" in me.koi("doctor", ok=False)  # not logged in yet
    me.log_in(tool)
    assert "0 failed" in me.koi("doctor")

    ticket_id = re.search(r"T-\d+", me.koi("idea", "Add a greeting"))[0]
    engine = me.work_until_done(monkeypatch, ticket_id)

    me.git("fetch", "-q")  # koi lands merges on the remote
    assert me.git("show", f"origin/{engine.cfg.git.work_branch}:feature.py") == "print('hi')"
    runs = engine.store.runs(ticket_id)
    assert {"builder", "reviewer"} <= {r["role"] for r in runs}
    assert {r["tool"] for r in runs} == {tool}
    seen = [_seen(r, tool) for r in runs]
    if tool == "claude":
        assert all(s["claude_secrets"] == ["CLAUDE_CODE_OAUTH_TOKEN"] and not s["openai_key_set"] for s in seen)
        assert re.search(r"session .* 5% ", me.koi("get", "usage"))  # koi read the limits of this login
        return
    assert all(s["auth_readable"] and s["claude_secrets"] == [] and s["model"] is None for s in seen)
    me.koi("status")
    me.koi("get", ticket_id)
    events = "\n".join(e["message"] for e in engine.store.events(500))
    printed = capfd.readouterr()
    for text in (me.said, events, printed.out + printed.err):
        assert not re.search("claude|anthropic", text, re.I), text


def test_own_model_gets_a_config_and_its_next_steps(tmp_path, monkeypatch):
    me = Newcomer(tmp_path)
    assert "AI tool for new projects: local-ai" in me.install("local-ai")
    url = "http://127.0.0.1:9/v1"  # nothing answers there, whatever this machine runs
    out = me.koi("init", "--yes", "--tool", "local-ai", "--local-model", "x", "--local-url", url, "--runner", "local")
    steps = out[out.index("NEXT STEPS"):]
    assert "ollama serve" in steps and url in steps and "`codex`" in steps
    assert "claude" not in steps.lower() and "codex login" not in steps

    monkeypatch.setenv("HOME", str(me.home))
    cfg = config_mod.load("habits")
    assert (cfg.tool, cfg.local.model, cfg.local.base_url, cfg.runner.kind) == ("local-ai", "x", url, "local")
