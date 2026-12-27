import dataclasses
import io
import os
import re
import stat
from contextlib import redirect_stdout
from pathlib import Path

import pytest
import yaml

from koi import config as config_mod, paths, projects, settings, settings_aliases
from koi.settings import RESET
from koi.settings_sections import LIVE_GLOBAL

SECTION_CLASSES = {
    "billing": config_mod.BillingConfig, "runner": config_mod.RunnerConfig, "limits": config_mod.LimitsConfig,
    "git": config_mod.GitConfig, "brain": config_mod.BrainConfig, "telegram": config_mod.TelegramConfig,
    "models": config_mod.ModelsConfig,
    "jobs": config_mod.JobsConfig,
    "code": config_mod.CodeConfig,
    "proof": config_mod.ProofConfig,
    "planner": config_mod.PlannerConfig,
}


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("KOI_HOME", str(tmp_path / "koi"))
    return tmp_path / "koi"


@pytest.fixture
def demo(home, repo):
    projects.init_project(repo, "demo")
    return "demo"

GLOBAL_FILE_ONLY = {"defaults", "max_parallel"}  # max_parallel: legacy, migrated to defaults.billing  # edited in config/koi.yaml, not through `koi config`


# ------------------------------------------------------------------ schema
def test_every_dataclass_field_has_a_setting():
    missing = []
    for section, cls in SECTION_CLASSES.items():
        for f in dataclasses.fields(cls):
            if (cls.__name__, f.name) in settings.NOT_SETTINGS:
                continue
            if settings_aliases.canonical(f"{section}.{f.name}") not in settings.REGISTRY:
                missing.append(f"{section}.{f.name}")
    for f in dataclasses.fields(config_mod.GlobalConfig):
        if f.name in GLOBAL_FILE_ONLY:
            continue
        if f.name != "kai" and f.name not in settings.REGISTRY:
            missing.append(f.name)
    for f in dataclasses.fields(config_mod.RoleConfig):
        if ("RoleConfig", f.name) in settings.NOT_SETTINGS:
            continue
        for role in config_mod.ROLES:
            if f"roles.{role}.{f.name}" not in settings.REGISTRY:
                missing.append(f"roles.{role}.{f.name}")
    for role in config_mod.ROLES:
        for c in config_mod.TIERS:
            if f"models.routing.{role}.{c}" not in settings.REGISTRY:
                missing.append(f"models.routing.{role}.{c}")
            if f"models.effort.{role}.{c}" not in settings.REGISTRY:
                missing.append(f"models.effort.{role}.{c}")
    assert "project.enabled" in settings.REGISTRY
    for name in config_mod.SECRET_NAMES:
        assert settings.REGISTRY[name].secret
    assert missing == [], f"add a Setting for: {missing}"


def test_defaults_come_from_the_dataclasses():
    for section, cls in SECTION_CLASSES.items():
        inst = cls()
        for f in dataclasses.fields(cls):
            key = settings_aliases.canonical(f"{section}.{f.name}")
            if key in settings.REGISTRY and f.name not in ("work_branch", "release_branch"):
                assert settings.REGISTRY[key].default == getattr(inst, f.name), key
    g = config_mod.GlobalConfig()
    for f in dataclasses.fields(g):
        if f.name in GLOBAL_FILE_ONLY:
            continue
        if f.name == "kai":
            assert settings.REGISTRY["kai.model"].default == g.kai.model
        else:
            assert settings.REGISTRY[f.name].default == getattr(g, f.name)
    assert settings.REGISTRY["roles.programmer.max_turns"].default == config_mod.DEFAULT_ROLES["programmer"].max_turns
    assert settings.REGISTRY["models.routing.reviewer.large"].default == config_mod._default_routing()["reviewer"]["large"]
    src = Path(settings.__file__).read_text()
    assert "koi-agent:latest" not in src and "24000" not in src  # no duplicated default literals


def test_registry_is_well_formed():
    for s in settings.REGISTRY.values():
        assert s.scope in settings.SCOPES and s.type in settings.TYPES and s.group in settings.GROUPS, s
        assert s.help
        # project settings apply live, except repo and runner.kind; global settings (but those a job reads) and secrets need a restart
        assert s.restart == (s.scope != "project" and s.key not in LIVE_GLOBAL or s.key in settings.RESTART_KEYS), s.key
        if s.type == "enum":
            assert s.choices and (s.default in s.choices)
    with pytest.raises(dataclasses.FrozenInstanceError):
        settings.REGISTRY["max_agents_total"].default = 3


# ------------------------------------------------------------------ parse / validate
@pytest.mark.parametrize("key,text,value", [
    ("billing.max_parallel", "3", 3), ("billing.reserve_for_me", "0.5", 0.5), ("billing.per_day_usd", "7", 7.0),
    ("git.push", "yes", True), ("git.push", "OFF", False), ("git.push", "true", True), ("git.push", "no", False),
    ("telegram.chat_ids", "1, 2", [1, 2]), ("telegram.chat_ids", "[3]", [3]), ("telegram.chat_ids", "", []),
    ("brain.append_only", "A.md,B.md", ["A.md", "B.md"]), ("git.verify_command", "null", None),
    ("git.verify_command", "make test", "make test"), ("runner.kind", "local", "local"),
])
def test_parse_strings(key, text, value):
    s = settings.find(key)
    assert settings.validate(s, settings.parse(s, text)) == value


def test_parse_json_values():
    assert settings.parse(settings.find("billing.per_day_usd"), 5) == 5.0
    assert settings.parse(settings.find("git.push"), False) is False
    assert settings.parse(settings.find("telegram.chat_ids"), [1]) == [1]


@pytest.mark.parametrize("key,value,msg", [
    ("billing.max_parallel", "x", "whole number"), ("billing.max_parallel", 0, "at least 1"),
    ("billing.max_parallel", True, "whole number"), ("billing.max_parallel", 1.5, "whole number"),
    ("billing.reserve_for_me", "2", "at most 1"), ("billing.reserve_for_me", "nan", "a number"),
    ("billing.mode", "free", "one of subscription, api"), ("git.push", "maybe", "true or false"),
    ("telegram.chat_ids", "a,b", "whole numbers"), ("dashboard_port", "70000", "at most 65535"),
    ("git.remote", "", "non-empty"), ("billing.max_parallel", None, "value is required"),
])
def test_validation_errors(key, value, msg):
    s = settings.find(key)
    with pytest.raises(ValueError, match=re.escape(msg)):
        settings.validate(s, settings.parse(s, value))


def test_unknown_key_suggests():
    with pytest.raises(ValueError, match="billing.max_parallel"):
        settings.find("billing.maxparallel")


# ------------------------------------------------------------------ get / set / reset
def test_get_set_reset_project(demo):
    info = settings.get("project", demo, "billing.max_parallel")
    assert info == {"key": "billing.max_parallel", "value": 2, "default": 2, "is_default": True, "set": True,
                    "restart": False}
    assert settings.get("project", demo, "billing.slow_band")["set"] is False
    path = settings.set_value("project", demo, "billing.max_parallel", "4")
    assert path == paths.project_config(demo)
    assert config_mod.load(demo).billing.max_parallel == 4
    assert settings.get("project", demo, "billing.max_parallel")["is_default"] is False
    assert settings.set_value("project", demo, "billing.max_parallel", 4) is None  # unchanged: no write
    settings.reset_to_default("project", demo, "billing.max_parallel")
    assert "max_parallel" not in path.read_text().split("billing:")[1].split("runner:")[0]
    assert config_mod.load(demo).billing.max_parallel == 2


def test_apply_changes_validates_all_before_writing(demo):
    path = paths.project_config(demo)
    before = path.read_text()
    with pytest.raises(ValueError) as e:
        settings.apply_changes("project", demo, {"billing.max_parallel": 3, "runner.kind": "vm",
                                                 "limits.max_attempts": "0"})
    assert "runner.kind" in str(e.value) and "limits.max_attempts" in str(e.value)
    assert path.read_text() == before
    assert not paths.config_backups_dir().exists()
    settings.apply_changes("project", demo, {"billing.max_parallel": 3, "runner.kind": "local",
                                             "roles.reviewer.model": "opus", "git.auto_merge": RESET})
    cfg = config_mod.load(demo)
    assert (cfg.billing.max_parallel, cfg.runner.kind, cfg.roles["reviewer"].model) == (3, "local", "opus")
    assert len(list(paths.config_backups_dir().iterdir())) == 1  # one write for the whole batch


def test_loader_breakage_is_rejected(demo):
    path = paths.project_config(demo)
    with pytest.raises(ValueError, match="would break the config.*repo"):
        settings.reset_to_default("project", demo, "project.repo")
    before = path.read_text()
    path.write_text(before + "\n")
    text = path.read_text()
    # a file koi itself would not load (unknown key) is not made worse silently
    path.write_text(text.replace("billing:\n", "billing:\n  bogus: 1\n"))
    broken = path.read_text()
    with pytest.raises(ValueError, match="unknown BillingConfig keys"):
        settings.set_value("project", demo, "billing.mode", "api")
    assert path.read_text() == broken


def test_scope_mismatch(demo):
    with pytest.raises(ValueError, match="is a global setting"):
        settings.get("project", demo, "max_agents_total")
    with pytest.raises(ValueError, match="need a project"):
        settings.get("project", None, "billing.mode")
    with pytest.raises(ValueError, match="no project named"):
        settings.get("project", "nope", "billing.mode")


def test_global_scope_creates_file(home):
    assert settings.get("global", None, "max_agents_total")["value"] is None
    settings.set_value("global", None, "dashboard_port", "8080")
    assert config_mod.load_global().dashboard_port == 8080
    settings.reset_to_default("global", None, "dashboard_port")
    assert config_mod.load_global().dashboard_port == 7777


def test_old_base_branch_only_file_loads_and_edits(home, repo):
    path = paths.project_config("old")
    path.parent.mkdir(parents=True)
    path.write_text(f"# old file\nproject:\n  repo: {repo}  # mine\ngit:\n  base_branch: trunk\nmy_extra: 1\n")
    settings.set_value("project", "old", "git.auto_merge", True)
    text = path.read_text()
    assert text == (f"# old file\nproject:\n  repo: {repo}  # mine\ngit:\n  base_branch: trunk\n"
                    "  auto_merge: true\nmy_extra: 1\n")
    cfg = config_mod.load("old")
    assert cfg.git.work_branch == "trunk" and cfg.git.auto_merge


# ------------------------------------------------------------------ secrets
def test_secrets_never_returned_and_mode_600(demo):
    token = "ghp_SECRET_value_123"
    settings.set_value("secret_project", demo, "GITHUB_TOKEN", token)
    env = paths.project_env(demo)
    assert stat.S_IMODE(env.stat().st_mode) == 0o600
    info = settings.get("secret_project", demo, "GITHUB_TOKEN")
    assert info["set"] is True and token not in repr(info) and "value" not in info
    assert config_mod.load(demo).secret("GITHUB_TOKEN") == token
    for b in paths.config_backups_dir().iterdir():
        assert stat.S_IMODE(b.stat().st_mode) == 0o600
    settings.set_value("secret_project", demo, "GITHUB_TOKEN", token + "2")
    assert all(stat.S_IMODE(b.stat().st_mode) == 0o600 for b in paths.config_backups_dir().iterdir())
    settings.reset_to_default("secret_project", demo, "GITHUB_TOKEN")
    assert settings.get("secret_project", demo, "GITHUB_TOKEN")["set"] is False


def test_secret_errors_do_not_echo_value(home):
    bad = "sk-bad value\nwith newline"
    with pytest.raises(ValueError) as e:
        settings.set_value("secret_shared", None, "ANTHROPIC_API_KEY", bad)
    assert "sk-bad" not in str(e.value) and "newline" not in str(e.value)
    with pytest.raises(ValueError) as e:
        settings.set_value("secret_shared", None, "ANTHROPIC_API_KEY", " sk-pad")
    assert "sk-pad" not in str(e.value)
    assert not paths.secrets_env().exists()


def test_shared_secret_created_600(home):
    settings.set_value("secret_shared", None, "TELEGRAM_BOT_TOKEN", "123:abc")
    assert stat.S_IMODE(paths.secrets_env().stat().st_mode) == 0o600
    assert config_mod.read_dotenv(paths.secrets_env()) == {"TELEGRAM_BOT_TOKEN": "123:abc"}


def test_backups_pruned_to_20(demo):
    for i in range(23):
        settings.set_value("project", demo, "limits.max_bounces", i + 1)
    names = [p.name for p in paths.config_backups_dir().iterdir()]
    assert len(names) == 20 and all(n.endswith("-projects__demo.yaml") for n in names)
    assert all(re.match(r"^\d{8}T\d{12}Z-", n) for n in names)


# ------------------------------------------------------------------ docs
def test_settings_page_table_is_generated():
    readme = (Path(__file__).parents[1] / "docs" / "settings.md").read_text()
    m = re.search(r"<!-- settings:start -->\n(.*?)<!-- settings:end -->", readme, re.S)
    assert m, "docs/settings.md needs the settings table markers"
    assert m.group(1) == settings.markdown(), "run: python3 -m koi.settings --markdown and paste it into docs/settings.md"


def test_markdown_cli():
    out = io.StringIO()
    with redirect_stdout(out):
        assert settings.main(["--markdown"]) == 0
    assert out.getvalue().startswith("| key | type | default | allowed | restart | set in | help |")
    assert settings.main([]) == 2


def test_validation_does_not_touch_environ(demo):
    paths.ensure_secret_file(paths.secrets_env(), "TELEGRAM_BOT_TOKEN=zzz\n")
    os.environ.pop("TELEGRAM_BOT_TOKEN", None)
    settings.set_value("project", demo, "git.push", False)
    assert "TELEGRAM_BOT_TOKEN" not in os.environ
    assert yaml.safe_load(paths.project_config(demo).read_text())["git"]["push"] is False


def test_tool_setting_is_validated_and_saved(demo):
    assert settings.find("tool").choices == ("claude", "codex", "copilot", "gemini", "local-ai")
    with pytest.raises(ValueError, match="tool: expected one of claude"):
        settings.validate(settings.find("tool"), "nope")
    settings.set_value("project", demo, "tool", "claude")
    assert config_mod.load(demo).tool == "claude"
    with pytest.raises(ValueError, match="tool"):
        settings.set_value("project", demo, "tool", "nope")
    assert config_mod.load(demo).tool == "claude"  # the bad value was not written


# ------------------------------------------------------------------ machine-wide scope (T-134)
def test_global_default_roundtrip_and_origin(demo):
    assert settings.resolve(demo, "limits.max_replans")["origin"] == "built-in default"
    settings.set_value("global_default", None, "limits.max_replans", "5")
    assert "defaults:" in paths.global_config().read_text()
    assert config_mod.load(demo).limits.max_replans == 5
    r = settings.resolve(demo, "limits.max_replans")
    assert (r["origin"], r["value"], r["machine_value"], r["set_in_machine"]) == ("machine-wide", 5, 5, True)
    settings.set_value("project", demo, "limits.max_replans", 7)
    r = settings.resolve(demo, "limits.max_replans")
    assert (r["origin"], r["value"], r["project_value"], r["machine_value"]) == ("project", 7, 7, 5)
    assert settings.overrides("limits.max_replans") == [demo]
    settings.reset_to_default("project", demo, "limits.max_replans")
    assert settings.resolve(demo, "limits.max_replans")["origin"] == "machine-wide"
    assert settings.overrides("limits.max_replans") == []
    settings.reset_to_default("global_default", None, "limits.max_replans")
    assert settings.resolve(demo, "limits.max_replans")["origin"] == "built-in default"
    assert config_mod.load_global().defaults == {}  # file stays valid, no empty `defaults:`
    assert "defaults" not in paths.global_config().read_text()


def test_project_only_keys_refused_machine_wide(home):
    for key in ("project.repo", "project.enabled", "runner.kind", "ANTHROPIC_API_KEY", "dashboard_port"):
        with pytest.raises(ValueError):
            settings.apply_changes("global_default", None, {key: "x"})


def test_legacy_max_parallel(home):
    paths.global_config().parent.mkdir(parents=True, exist_ok=True)
    paths.global_config().write_text("max_parallel: 4\ndashboard_port: 8000\n")
    with pytest.raises(ValueError, match="billing.max_parallel"):
        settings.find("max_parallel")
    settings.set_value("global", None, "dashboard_port", 8001)
    text = paths.global_config().read_text()
    assert "\nmax_parallel" not in "\n" + text
    g = config_mod.load_global()
    assert g.defaults == {"billing": {"max_parallel": 4}} and g.dashboard_port == 8001


def test_legacy_does_not_override_new(home):
    paths.global_config().parent.mkdir(parents=True, exist_ok=True)
    paths.global_config().write_text("max_parallel: 4\ndefaults:\n  billing:\n    max_parallel: 3\n")
    settings.set_value("global", None, "dashboard_port", 8001)
    assert config_mod.load_global().defaults == {"billing": {"max_parallel": 3}}


def test_max_agents_total(home):
    settings.set_value("global", None, "max_agents_total", "3")
    assert config_mod.load_global().max_agents_total == 3
    with pytest.raises(ValueError):
        settings.set_value("global", None, "max_agents_total", "0")
    settings.reset_to_default("global", None, "max_agents_total")
    assert config_mod.load_global().max_agents_total is None


def test_resolve_secrets_never_values(demo):
    assert settings.resolve(demo, "ANTHROPIC_API_KEY")["origin"] == "not set"
    settings.set_value("secret_shared", None, "ANTHROPIC_API_KEY", "tok-shared")
    assert settings.resolve(demo, "ANTHROPIC_API_KEY")["origin"] == "machine-wide"
    settings.set_value("secret_project", demo, "ANTHROPIC_API_KEY", "tok-proj")
    r = settings.resolve(demo, "ANTHROPIC_API_KEY")
    assert r["origin"] == "project" and "tok" not in repr(r)
    assert settings.overrides("ANTHROPIC_API_KEY") == [demo]


def test_sweep_and_solo_default_true():
    assert settings.REGISTRY["sweep.enabled"].default is True
    assert settings.REGISTRY["lane.solo"].default is True


def test_auto_ideas_setting_loads_and_overrides(demo):
    assert config_mod.load(demo).auto_ideas.enabled is True  # no auto_ideas key in the file
    settings.set_value("project", demo, "auto_ideas.enabled", "false")
    assert config_mod.load(demo).auto_ideas.enabled is False
    settings.set_value("project", demo, "auto_ideas.max_open", "3")
    assert config_mod.load(demo).auto_ideas.max_open == 3
