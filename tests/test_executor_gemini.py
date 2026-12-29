"""The Gemini adapter: exact script text, the login it picks, usage parsing, and the places that list the tools."""
import json
import os
import subprocess
from pathlib import Path

import pytest

from koi import detect, executors, tool_smoke, tool_versions
from koi.config import Config
from koi.config_secrets import SECRET_NAMES
from koi.executors import credentials
from koi.executors.gemini import LOGIN, GeminiExecutor
from koi.runners import RunSpec, docker as docker_runner

STREAM = Path(__file__).parent / "fixtures" / "streams" / "gemini.jsonl"


def _spec(tmp_path, model=""):
    return RunSpec(run_id=1, ticket_id="T-001", role="programmer", model=model, workdir=tmp_path,
                   tools=[], max_turns=5, tool="gemini")


def _usage(tmp_path, *events):
    (tmp_path / "out").mkdir(exist_ok=True)
    (tmp_path / "out" / "stream.jsonl").write_text("\n".join(e if isinstance(e, str) else json.dumps(e) for e in events))
    return GeminiExecutor().parse_usage(tmp_path)


def _said(text, **data):
    return {"type": "message", "role": "assistant", "content": text, **data}


def _result(status="success", **data):
    return {"type": "result", "status": status, **data}


# ------------------------------------------------------------------ the command
def test_script_text(tmp_path):
    assert GeminiExecutor().script(_spec(tmp_path, "gem 5"), "/w ork") == (
        LOGIN + "GEMINI_CLI_TRUST_WORKSPACE=true GEMINI_SANDBOX=false "
        "gemini --output-format stream-json --approval-mode yolo --include-directories '/w ork/out,/w ork/ctx' "
        "--model 'gem 5' < <(cat '/w ork/ctx/system.md' '/w ork/ctx/prompt.md') "
        "> '/w ork/out/stream.jsonl' 2> '/w ork/out/stderr.log'\n")


@pytest.mark.parametrize("model", ["", "gemini default", "haiku", "opus", "claude-sonnet-4.5"])
def test_names_that_are_not_geminis_are_left_out(tmp_path, model):
    assert "--model" not in GeminiExecutor().script(_spec(tmp_path, model), "/w")


@pytest.mark.parametrize("key, file, want", [
    ("sk-VALUE", True, ""), ("sk-VALUE", False, ""), ("", True, "true"), (None, True, "true"), (None, False, "")])
def test_the_key_wins_over_the_login_file(tmp_path, key, file, want):
    if file:
        (tmp_path / ".gemini").mkdir()
        (tmp_path / ".gemini" / "oauth_creds.json").write_text("{}")
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), **({} if key is None else {"GEMINI_API_KEY": key})}
    r = subprocess.run(["bash", "-c", LOGIN + 'echo "[$GOOGLE_GENAI_USE_GCA]"'], env=env, capture_output=True, text=True)
    assert (r.stdout, r.stderr) == (f"[{want}]\n", "")


# ------------------------------------------------------------------ usage
def test_a_clean_run(tmp_path):
    u = _usage(tmp_path, {"type": "init", "session_id": "s1", "model": "m"}, _said("one"), "garbage", 7, {"type": "new"},
               {"type": "message", "role": "user", "content": "no"}, _said("t", delta=True), _said("wo", delta=True),
               _result(stats={"input_tokens": 100, "cached": 60, "output_tokens": 5}))
    assert (u.is_error, u.subtype, u.text, u.num_turns, u.session_id) == (False, "success", "two", 2, "s1")
    assert (u.cost_usd, u.input_tokens, u.cache_read_tokens, u.output_tokens) == (0.0, 100, 60, 5)


def test_a_tool_call_starts_a_new_message(tmp_path):
    u = _usage(tmp_path, _said("I look.", delta=True), {"type": "tool_use"}, {"type": "tool_result"},
               _said("Done.", delta=True), _result())
    assert (u.text, u.num_turns) == ("Done.", 2)


@pytest.mark.parametrize("stats", [None, 3, {}, {"input_tokens": "?", "cached": None, "output_tokens": True}])
def test_without_numbers_everything_is_zero(tmp_path, stats):
    u = _usage(tmp_path, _said("ok"), _result(stats=stats))
    assert not u.is_error and (u.cost_usd, u.input_tokens, u.output_tokens, u.cache_read_tokens) == (0.0, 0, 0, 0)


@pytest.mark.parametrize("events", [
    [], [_said("cut off")], [_said("x"), _result("error")], [_said("x"), {"type": "result"}],
    [_result(None)], [_said(None), {"type": "error"}]])
def test_anything_but_a_clean_result_is_an_error(tmp_path, events):
    assert _usage(tmp_path, *events).is_error


def test_no_stream_is_an_error(tmp_path):
    assert GeminiExecutor().parse_usage(tmp_path).is_error


def test_an_error_tells_why(tmp_path):
    error = {"type": "error", "severity": "error", "message": "something broke"}
    u = _usage(tmp_path, _said("working"), error, _result("error"))
    assert u.is_error and u.api_error == u.text == "something broke" and not u.limit_hit
    u = _usage(tmp_path, error, _said("went on"), _result())  # the CLI recovered
    assert (u.is_error, u.api_error, u.text) == (False, None, "went on")


def test_a_quota_error_is_a_usage_limit(tmp_path):
    """The recorded stream ends on Google's own wording, which has no "limit" in it."""
    u = _usage(tmp_path, *STREAM.read_text().splitlines())
    assert u.is_error and u.limit_hit and u.text == "You exceeded your current quota"
    assert (u.input_tokens, u.cache_read_tokens, u.output_tokens) == (1000, 400, 50)


# ------------------------------------------------------------------ the lists of tools
def test_needs_and_the_lists_of_tools():
    needs = executors.get("gemini").needs
    assert (needs.binary, needs.env, needs.billing) == ("gemini", ("GEMINI_API_KEY",), "api")
    assert "gemini" in executors.project_names() and "gemini" in detect.AI_CLIS and "GEMINI_API_KEY" in SECRET_NAMES
    assert not getattr(executors.get("gemini"), "mcp", False)


def test_image_build_argument():
    cmd = docker_runner.build_command("t", tools=docker_runner.parse_tools("claude,gemini"), versions={"gemini": "1.2.3"})
    assert "KOI_TOOLS=claude,gemini" in cmd and "koi.tools=claude,gemini" in cmd and "GEMINI_VERSION=1.2.3" in cmd
    text = (docker_runner.image_dir() / "Dockerfile").read_text()
    assert "*,gemini,*)" in text and "@google/gemini-cli@${GEMINI_VERSION}" in text
    assert tool_versions.pin("gemini") == "latest"


def test_prompts_of_the_weekly_check_need_permission(repo, tmp_path):
    assert tool_smoke.costs_money(Config(name="p", repo=repo, dir=tmp_path), "gemini")


def test_login_texts_name_the_key_first_and_no_command_that_does_not_exist():
    step = credentials.login_steps("gemini", "subscription", "F")
    _, fix = credentials.login_help("gemini", "subscription", "F")
    for text in (step, fix):
        assert text.index("GEMINI_API_KEY") < text.index("run `gemini` once") and "gemini login" not in text
