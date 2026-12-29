"""`local-ai` without an engine: config, validation, codex arguments, run.sh, cap, Docker args, image tools."""
import datetime as dt
import subprocess
from types import SimpleNamespace

import pytest

from koi import (
    budget, config as config_mod, executors, image_tools, local_ai, settings, config_template,
    settings_registry,
)
from koi.config import RunnerConfig
from koi.local_ai import LocalConfig
from koi.runners import RunSpec, write_script
from koi.runners.docker import DockerRunner
from koi.runners.local import LocalRunner
from koi.store import Store

SECRET = "s3cr3t-value"
MODEL = "local:\n  model: qwen2.5-coder:14b\n"


def load(tmp_path, extra=""):
    p = tmp_path / "p.yaml"
    p.write_text(f"project:\n  name: wf\n  repo: {tmp_path}\n{extra}")
    return config_mod.load(p, with_secrets=False)


def spec(tmp_path, cfg, model="qwen2.5-coder:14b"):
    _, env, secrets = local_ai.run_settings(cfg, "local-ai")
    (tmp_path / "w" / "ctx").mkdir(parents=True, exist_ok=True)
    (tmp_path / "w" / "out").mkdir(exist_ok=True)
    return RunSpec(run_id=3, ticket_id="T-1", role="programmer", model=model, workdir=tmp_path / "w", tools=[],
                   max_turns=1, tool="local-ai", env=env, secret_env=secrets)


# ---- config
def test_config_without_local_loads_with_defaults(tmp_path):
    cfg = load(tmp_path)
    assert cfg.tool == "claude" and cfg.local == LocalConfig()


@pytest.mark.parametrize("use", [
    "tool: local-ai\n", "fallback_tool: local-ai\n",
    "workflow:\n  - {id: build, kind: agent, roles: [programmer], tool: local-ai, on_pass: done}\n"
    "  - {id: done, kind: automatic}\n",
])
def test_all_three_uses_load_and_need_a_model(tmp_path, use):
    assert load(tmp_path, use + MODEL).local.model == "qwen2.5-coder:14b"
    with pytest.raises(ValueError, match="local-ai needs local.model"):
        load(tmp_path, use)


@pytest.mark.parametrize("raw,msg", [
    ("x", "mapping"), ({"nope": 1}, "unknown local keys: nope"), ({"model": 3}, "local.model"),
    ({"base_url": "localhost:11434"}, "http"), ({"base_url": "http://"}, "http"),
    ({"base_url": "http://h:port/v1"}, "http"), ({"wire_api": "grpc"}, "responses, chat"),
])
def test_build_rejects(raw, msg):
    with pytest.raises(ValueError, match=msg):
        local_ai.build(raw)


def test_login_in_the_url_is_refused_without_repeating_it():
    with pytest.raises(ValueError, match="KOI_LOCAL_API_KEY") as e:
        local_ai.build({"base_url": f"http://me:{SECRET}@host/v1"})
    assert SECRET not in str(e.value)


def test_template_is_valid_yaml_with_the_local_block():
    import yaml
    text = config_template.TEMPLATE
    assert "#   model: qwen2.5-coder:14b" in text
    block = text[text.index("# local:"):text.index("billing:")]
    assert local_ai.build(yaml.safe_load(block.replace("# ", "", 1).replace("\n# ", "\n"))["local"]).model


@pytest.mark.parametrize("url,want", [
    ("http://localhost:11434/v1", "http://host.docker.internal:11434/v1"),
    ("http://127.0.0.1/v1", "http://host.docker.internal/v1"),
    ("https://[::1]:8080/v1", "https://host.docker.internal:8080/v1"),
    ("http://192.168.1.5:1234/v1", "http://192.168.1.5:1234/v1"),
    ("https://localhost.example.com/v1", "https://localhost.example.com/v1"),
])
def test_container_url(url, want):
    assert local_ai.container_url(url) == want


def test_codex_overrides():
    args = local_ai.codex_overrides(LocalConfig(), "http://h/v1", False)
    assert args == ["-c", 'model_provider="koi_local"', "-c", 'model_providers.koi_local.name="koi local"',
                    "-c", 'model_providers.koi_local.base_url="http://h/v1"',
                    "-c", 'model_providers.koi_local.wire_api="responses"']
    assert local_ai.codex_overrides(LocalConfig(), "http://h/v1", True)[-1] == \
        'model_providers.koi_local.env_key="KOI_LOCAL_API_KEY"'


# ---- run.sh
def test_run_script_docker_and_local(tmp_path, cfg):
    cfg.local = LocalConfig(model="qwen2.5-coder:14b")
    cfg.runner.kind = "docker"
    text = write_script(spec(tmp_path, cfg), "/work").read_text()
    assert "codex exec" in text and 'model_provider="koi_local"' in text and "--model qwen2.5-coder:14b" in text
    assert 'base_url="http://host.docker.internal:11434/v1"' in text and "env_key" not in text
    cfg.runner.kind = "local"
    assert 'base_url="http://localhost:11434/v1"' in write_script(spec(tmp_path, cfg), "/work").read_text()


def test_a_model_with_a_claude_like_name_is_still_passed(tmp_path, cfg):
    cfg.local = LocalConfig(model="claude-distill:7b")
    assert "--model claude-distill:7b" in write_script(spec(tmp_path, cfg, "claude-distill:7b"), "/work").read_text()


def test_key_is_named_never_written(tmp_path, cfg, monkeypatch):
    monkeypatch.setenv("KOI_LOCAL_API_KEY", SECRET)
    cfg.local = LocalConfig(model="m")
    cfg.runner.kind = "docker"
    seen = []
    monkeypatch.setattr(subprocess, "run", lambda a, **k: seen.append(a) or subprocess.CompletedProcess(a, 0, "", ""))
    s = spec(tmp_path, cfg)
    DockerRunner(RunnerConfig()).start(s)
    argv, text = seen[0], (s.workdir / "ctx" / "run.sh").read_text()
    assert 'env_key="KOI_LOCAL_API_KEY"' in text and SECRET not in text
    assert "KOI_LOCAL_API_KEY" in argv and not any(SECRET in a for a in argv)
    assert argv[argv.index("--add-host") + 1] == "host.docker.internal:host-gateway"


def test_local_runner_commands_do_not_see_the_key(tmp_path, monkeypatch):
    monkeypatch.setenv("KOI_LOCAL_API_KEY", SECRET)
    assert SECRET not in LocalRunner().run_command(tmp_path, "env", 30)[1]


# ---- usage, cap, image, settings
def test_usage_is_free_and_needs_no_login(tmp_path):
    ex = executors.get("local-ai")
    assert (ex.needs.binary, ex.needs.env, ex.needs.billing) == ("codex", (), "none")
    assert "local-ai" in executors.project_names()
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "stream.jsonl").write_text(
        '{"type":"turn.completed","usage":{"input_tokens":9,"output_tokens":2}}\n')
    u = ex.parse_usage(tmp_path)
    assert (u.input_tokens, u.output_tokens, u.cost_usd, u.is_error) == (9, 2, 0.0, False)


def test_run_cap_applies_but_dollar_caps_do_not(cfg):
    now = dt.datetime.now(dt.timezone.utc)
    store = Store(cfg.db_path)
    rid = store.add_run("T-1", "programmer", "m", tool="local-ai")
    store.update_run(rid, cost_usd=10_000)
    assert budget.tool_gate(cfg, store, "local-ai", lambda: now).allowed > 0
    cfg.tool_limits = {"local-ai": {"runs_per_day": 1}, "command": {"runs_per_day": 1}}
    g = budget.tool_gate(cfg, store, "local-ai", lambda: now)
    assert g.allowed == 0 and "tool_limits.local-ai.runs_per_day" in g.reason and g.resume_at > now
    store.add_run("T-1", "command", "", tool="command")
    assert budget.tool_gate(cfg, store, "command", lambda: now).allowed > 0


def test_image_tools_maps_to_codex():
    c = SimpleNamespace(tool="claude", fallback_tool="local-ai", workflow=SimpleNamespace(stages=[]))
    assert image_tools.tools_for(c) == ["claude", "codex"]


def test_settings_group():
    assert {s.key for s in settings_registry.all_settings("local")} == \
        {"local.base_url", "local.model", "local.wire_api", "KOI_LOCAL_API_KEY"}
    assert settings.find("KOI_LOCAL_API_KEY").secret
