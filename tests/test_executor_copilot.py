"""The Copilot adapter: exact script text, model names, usage parsing, and the places that list the tools."""
import json

import pytest

from koi import detect, executors, tool_smoke
from koi.config import Config
from koi.executors import credentials
from koi.executors.copilot import CopilotExecutor
from koi.runners import RunSpec, docker as docker_runner


def _spec(tmp_path, model=""):
    return RunSpec(run_id=1, ticket_id="T-001", role="programmer", model=model, workdir=tmp_path,
                   tools=[], max_turns=5, tool="copilot")


def _usage(tmp_path, *events):
    (tmp_path / "out").mkdir(exist_ok=True)
    (tmp_path / "out" / "stream.jsonl").write_text("\n".join(e if isinstance(e, str) else json.dumps(e) for e in events))
    return CopilotExecutor().parse_usage(tmp_path)


def _said(text, **data):
    return {"type": "assistant.message", "data": {"content": text, **data}}


def _result(code=0):
    return {"type": "result", "sessionId": "s1", "exitCode": code, "usage": {"premiumRequests": 1}}


def test_script_text(tmp_path):
    assert CopilotExecutor().script(_spec(tmp_path, "gpt 5"), "/w ork") == (
        "copilot --output-format json --allow-all-tools --no-ask-user --no-auto-update "
        "--add-dir '/w ork/out' --add-dir '/w ork/ctx' --model 'gpt 5' "
        "< <(cat '/w ork/ctx/system.md' '/w ork/ctx/prompt.md') "
        "> '/w ork/out/stream.jsonl' 2> '/w ork/out/stderr.log'\n")


@pytest.mark.parametrize("model", ["", "copilot default", "haiku", "sonnet", "opus", "fable"])
def test_names_that_are_not_copilots_are_left_out(tmp_path, model):
    assert "--model" not in CopilotExecutor().script(_spec(tmp_path, model), "/w")


@pytest.mark.parametrize("model", ["claude-sonnet-4.5", "gpt-5"])
def test_claude_models_are_passed_as_written(tmp_path, model):
    assert f"--model {model} " in CopilotExecutor().script(_spec(tmp_path, model), "/w")


def test_a_clean_run(tmp_path):
    u = _usage(tmp_path, _said("one", outputTokens=10), "garbage", 7, _said("helper", parentToolCallId="c1", outputTokens=5),
               _said("two", outputTokens="?"), {"type": "new.event"}, _result())
    assert (u.is_error, u.subtype, u.text, u.num_turns, u.session_id) == (False, "success", "two", 2, "s1")
    assert (u.cost_usd, u.input_tokens, u.output_tokens) == (0.0, 0, 15)


def test_without_numbers_everything_is_zero(tmp_path):
    u = _usage(tmp_path, _said("ok"), _result())
    assert not u.is_error and (u.cost_usd, u.input_tokens, u.output_tokens, u.cache_read_tokens) == (0.0, 0, 0, 0)


@pytest.mark.parametrize("events", [
    [], [_said("cut off")], [_said("x"), _result(1)], [_said("x"), {"type": "result", "sessionId": "s"}],
    [{"type": "result", "exitCode": False}], [{"type": "assistant.message", "data": "odd"}]])
def test_anything_but_a_clean_result_is_an_error(tmp_path, events):
    assert _usage(tmp_path, *events).is_error


def test_no_stream_is_an_error(tmp_path):
    assert CopilotExecutor().parse_usage(tmp_path).is_error


def test_a_session_error_tells_why(tmp_path):
    error = {"type": "session.error", "data": {"message": "You hit your usage limit"}}
    u = _usage(tmp_path, _said("working"), error, _result(1))
    assert u.is_error and u.api_error == u.text == "You hit your usage limit"
    u = _usage(tmp_path, error, _said("went on"), _result())  # the CLI recovered
    assert (u.is_error, u.api_error, u.text) == (False, None, "went on")


def test_needs_and_the_lists_of_tools():
    needs = executors.get("copilot").needs
    assert (needs.binary, needs.env, needs.billing) == ("copilot", ("COPILOT_GITHUB_TOKEN",), "subscription")
    assert "copilot" in executors.project_names() and "copilot" in detect.AI_CLIS
    assert not getattr(executors.get("copilot"), "mcp", False)


def test_image_build_argument():
    cmd = docker_runner.build_command("t", tools=docker_runner.parse_tools("claude,copilot"))
    assert "KOI_TOOLS=claude,copilot" in cmd and "koi.tools=claude,copilot" in cmd
    text = (docker_runner.image_dir() / "Dockerfile").read_text()
    assert "*,copilot,*)" in text and "@github/copilot@${COPILOT_VERSION}" in text


def test_prompts_of_the_weekly_check_need_permission(repo, tmp_path):
    cfg = Config(name="p", repo=repo, dir=tmp_path)
    assert [tool_smoke.costs_money(cfg, t) for t in ("claude", "codex", "copilot")] == [False, True, True]
    cfg.billing.mode = "api"
    assert tool_smoke.costs_money(cfg, "claude")


def test_login_texts_name_no_command_that_does_not_exist():
    step = credentials.login_steps("copilot", "subscription", "F")
    _, fix = credentials.login_help("copilot", "subscription", "F")
    for text in (step, fix):
        assert "COPILOT_GITHUB_TOKEN" in text and "Copilot Requests" in text and "copilot login" not in text
    assert credentials.auth_files("copilot") == []
