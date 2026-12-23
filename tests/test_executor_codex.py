"""The codex adapter: exact script text (quoting, stdin, redirects) and usage parsing."""
import subprocess

from koi import executors
from koi.executors.codex import CodexExecutor
from koi.runners import RunSpec


def _spec(tmp_path, model="gpt 5"):
    return RunSpec(run_id=1, ticket_id="T-001", role="programmer", model=model, workdir=tmp_path,
                   tools=[], max_turns=5, tool="codex")


def test_script_text_quotes_and_redirects(tmp_path):
    text = CodexExecutor().script(_spec(tmp_path), "/w ork")
    assert text == (
        "codex exec --json --skip-git-repo-check --sandbox workspace-write --add-dir '/w ork/out' "
        "-C '/w ork/repo' --model 'gpt 5' - "
        "< <(cat '/w ork/ctx/system.md' '/w ork/ctx/prompt.md') "
        "> '/w ork/out/stream.jsonl' 2> '/w ork/out/stderr.log'\n")


def test_script_stdin_is_system_then_prompt(tmp_path):
    root = tmp_path / "r"
    (root / "ctx").mkdir(parents=True)
    (root / "ctx" / "system.md").write_text("SYS\n")
    (root / "ctx" / "prompt.md").write_text("USER\n")
    (root / "out").mkdir()
    (root / "repo").mkdir()
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    fake = bin_ / "codex"
    fake.write_text("#!/usr/bin/env bash\ncat\nexit 7\n")
    fake.chmod(0o755)
    script = CodexExecutor().script(_spec(tmp_path, "m"), str(root))
    r = subprocess.run(["bash", "-c", script + 'echo "$?" > ' + str(root / "out" / "code")],
                       env={"PATH": f"{bin_}:/usr/bin:/bin"}, capture_output=True, text=True)
    assert (root / "out" / "stream.jsonl").read_text() == "SYS\nUSER\n"
    assert (root / "out" / "code").read_text().strip() == "7"  # codex's exit code, not cat's
    assert r.returncode == 0


def test_needs_and_selectable():
    ex = executors.get("codex")
    assert (ex.needs.binary, ex.needs.billing, ex.needs.env) == ("codex", "api", ("OPENAI_API_KEY",))
    assert "codex" in executors.project_names()


def test_parse_usage_sample(tmp_path):
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "stream.jsonl").write_text(
        '{"type":"thread.started","thread_id":"t1"}\n'
        '{"type":"turn.completed","usage":{"input_tokens":100,"cached_input_tokens":40,"output_tokens":7}}\n'
        '{"type":"turn.completed","usage":{"input_tokens":5,"output_tokens":1}}\n')
    u = executors.get("codex").parse_usage(tmp_path)
    assert (u.input_tokens, u.cache_read_tokens, u.output_tokens, u.num_turns, u.cost_usd, u.is_error) == \
        (105, 40, 8, 2, 0.0, False)
    (tmp_path / "out" / "stream.jsonl").write_text("garbage\n")
    assert executors.get("codex").parse_usage(tmp_path).is_error
