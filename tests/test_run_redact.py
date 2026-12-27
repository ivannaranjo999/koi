"""T-284: no secret from a transcript reaches the coordinator handoff or the next agent's context."""
import json

import pytest

from engine_helpers import make_engine
from koi import run_redact, transcript
from koi.config import McpConfig

KNOWN = "sk-ant-oat01-" + "k" * 60


def _tool(command):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": command}}]}}


def _error(content):
    return {"type": "user", "message": {"content": [{"type": "tool_result", "is_error": True, "content": content}]}}


def _write(path, *events):
    path.write_text("".join(json.dumps(e) + "\n" for e in events))
    return path


@pytest.mark.parametrize("text, hidden", [
    ("DB_PASSWORD=hunter22", "hunter22"),
    ("export STRIPE_SECRET_KEY='sk live 1'", "sk live 1"),
    ('{"AWS_SECRET_ACCESS_KEY": "abc/def+1"}', "abc/def+1"),
    (r'{\"NPM_TOKEN\": \"npm_1\"}', "npm_1"),
    ('NPM_TOKEN="cut off', "cut off"),
    ("DB_PASSWORD=a,b;c'd", "b;c'd"),
    (r'DB_PASSWORD="a\"b c"', "b c"),
    ("DATABASE_URL=postgres://app:pa55@db/x", "pa55"),
])
def test_values_of_an_env_dump_are_hidden(text, hidden):
    out = run_redact.hide_assigned(text)
    assert hidden not in out and "***" in out
    assert run_redact.hide_assigned(out) == out


def test_ordinary_text_stays():
    text = "MAX_TOKENS=4000 PATH=/usr/bin see https://example.com:8080/a@b, git@host:x.git, the token: is fine"
    assert run_redact.hide_assigned(text) == text


def test_a_secret_at_the_cut_is_hidden(tmp_path):
    path = _write(tmp_path / "stream.jsonl", _tool("x" * 120 + " " + KNOWN), _error([{"type": "text", "text": "y" * 110 + KNOWN}]))
    text = transcript.render(path, clean=lambda s: s.replace(KNOWN, "***"))
    assert "sk-ant" not in text and text.count("***") == 2
    assert "sk-ant" in transcript.render(path)  # `koi logs` on the host stays the raw view


def test_handoff_of_a_run_out_of_turns_has_no_secrets(cfg):
    cfg.secrets = {"CLAUDE_CODE_OAUTH_TOKEN": KNOWN, "MCP_LOGIN": "mcp-value-1"}
    cfg.mcp = McpConfig(servers={"docs": {"command": "docs-server", "secret_env": ["MCP_LOGIN"]}})

    def script(role, spec):
        out = spec.workdir / "out"
        (out / "exit_code").write_text("1")
        _write(out / "stream.jsonl", _tool("env | sort"), _error(f"HOME=/w\nDB_PASSWORD=hunter22\nX={KNOWN}"),
               _tool("curl -H mcp-value-1"),
               {"type": "result", "subtype": "error_max_turns", "is_error": True, "num_turns": 31, "total_cost_usd": 0.1})

    e = make_engine(cfg, script)
    t = e.board.create("X", status="planned", role="programmer", complexity="small")
    e.tick()
    e.tick()
    copies = [h.read_text() for h in e.board.handoffs(t.id)]
    copies += [p.read_text() for p in cfg.state_dir.rglob("ctx/handoffs/*") if p.is_file()]
    assert len(copies) >= 2 and all("env | sort" in c and "HOME=/w" in c for c in copies)
    for secret in (KNOWN, "sk-ant", "hunter22", "mcp-value-1"):
        assert not any(secret in c for c in copies)


def test_no_tail_when_the_secrets_cannot_be_read(cfg, monkeypatch, tmp_path):
    e = make_engine(cfg, lambda role, spec: None)
    t = e.board.create("X", complexity="small")
    _write(tmp_path / "stream.jsonl", _tool(f"echo {KNOWN}"))
    monkeypatch.setattr(run_redact, "known_values", lambda cfg: 1 / 0)
    run = e.store.run(e.store.add_run(t.id, "reviewer", "haiku"))
    e._out_of_turns(t, "reviewer", run, type("S", (), {"cost_usd": 0.0})(), tmp_path, tmp_path / "no", tmp_path / "handoff.md")
    (handoff,) = e.board.handoffs(t.id)
    assert "ran out of turns" in handoff.read_text() and KNOWN not in handoff.read_text()
