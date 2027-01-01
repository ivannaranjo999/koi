"""Settings koi no longer has: they never stop a file from loading, and leave the files once (T-621)."""

import copy
import json

import pytest
import yaml

from koi import cli, config as config_mod, fixed_values, jobs, paths, removed_settings, settings, upkeep_lock, yamledit
from koi.removed_rows import Removed
from koi.removed_settings import clean
from koi.store import Store

MACHINE = """\
# my machine
max_agents_total: 4   # both projects
tick_seconds: 3       # quicker
defaults:
  # the plan
  billing:
    mode: subscription
    max_parallel: 3   # enough
  limits:
    max_same_file: 3
    max_background: 2         # beside the agents
    # keep this note
    max_merging: 4            # more than usual
dashboard: false
"""
MACHINE_AFTER = """\
# my machine
max_agents_total: 4   # both projects
defaults:
  # the plan
  billing:
    mode: subscription
    max_parallel: 3   # enough
  limits:
    max_same_file: 3
    # keep this note
dashboard: false
"""
PROJECT = """\
project:
  name: alpha
  repo: {repo}

limits:
  run_timeout_min: 60
  warn_quiet_min: 10        # warn (never stop)
  warn_no_change_min: 45
  verify_cpus: "6"          # this machine
  tick_seconds: 5
  remote_sync_minutes: 5

git:
  release_branch: main      # releases
  push: false
models:
  small: haiku
  # my routing
  routing:
    builder: {{ medium: large }}   # better code
"""


@pytest.fixture
def home(tmp_path):
    """A koi.yaml and a project file like those of a real machine, with keys of an older koi."""
    paths.projects_config_dir().mkdir(parents=True)
    paths.global_config().write_text(MACHINE)
    paths.project_config("alpha").write_text(PROJECT.format(repo=tmp_path / "repo"))
    (tmp_path / "repo").mkdir()
    paths.board_dir("alpha").mkdir(parents=True)
    return tmp_path


def copies():
    d = paths.config_backups_dir()
    return sorted(p for p in d.iterdir()) if d.is_dir() else []


def snapshot():
    return {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in paths.config_dir().rglob("*")
            if p.is_file() and p != paths.checked_projects_file()}


# ------------------------------------------------------------------ the data
def test_clean_takes_the_rows_out_and_leaves_its_input_alone():
    raw = {"limits": {"max_merging": 4, "max_background": 2, "max_same_file": 3}, "git": {}}
    before = copy.deepcopy(raw)
    data, edits = clean(raw)
    assert data == {"limits": {"max_same_file": 3}, "git": {}} and raw == before
    assert [e.key for e in edits] == ["limits.max_background", "limits.max_merging"]
    assert [e.lost for e in edits] == ["", "limits.max_merging was 4, now always 2"]
    assert clean(data) == (data, [])


@pytest.mark.parametrize("raw", [None, [], "x", {}, {"limits": None}, {"limits": 5}, {"tick_seconds": 3}])
def test_nothing_to_clean(raw):
    assert clean(raw) == (raw, [])


def test_koi_yaml_has_its_own_keys_and_the_defaults():
    data, edits = clean({"tick_seconds": 3, "defaults": {"limits": {"max_merging": 4}}}, machine=True)
    assert data == {}  # sections it was the only content of go too
    assert [e.lost for e in edits] == ["tick_seconds was 3, now always 5",
                                       "defaults.limits.max_merging was 4, now always 2"]


def test_unused_keys_and_empty_values_lose_nothing():
    _, edits = clean({"limits": {"tick_seconds": 77, "max_merging": None}})
    assert [e.lost for e in edits] == ["", ""]


def test_a_star_stands_for_any_name(monkeypatch):
    monkeypatch.setattr(removed_settings, "PROJECT", (Removed("roles.*.max_parallel", 1),))
    data, edits = clean({"roles": {"uiux": {"max_parallel": 1}, "builder": {"model": "opus", "max_parallel": 3}}})
    assert data == {"roles": {"builder": {"model": "opus"}}}
    assert [e.lost for e in edits] == ["", "roles.builder.max_parallel was 3, now always 1"]


def test_a_value_can_move_to_another_key(monkeypatch, home):
    monkeypatch.setattr(removed_settings, "PROJECT", (
        Removed("limits.run_timeout_min", carry=lambda v: ("limits.max_same_file", v // 30)),))
    assert clean({"limits": {"run_timeout_min": 60}})[0] == {"limits": {"max_same_file": 2}}
    assert clean({"limits": {"run_timeout_min": 60, "max_same_file": 9}})[0] == {"limits": {"max_same_file": 9}}
    removed_settings.clean_files()
    limits = yaml.safe_load(paths.project_config("alpha").read_text())["limits"]
    assert limits["max_same_file"] == 2 and "run_timeout_min" not in limits


def test_the_table_names_no_setting_koi_still_has():
    for row in (*removed_settings.PROJECT, *removed_settings.MACHINE):
        with pytest.raises(ValueError):
            settings.find(row.key)
    assert settings.find("limits.verify_cpus")


# ------------------------------------------------------------------ loading
def test_files_with_removed_keys_load_without_being_changed(home):
    before = snapshot()
    cfg = config_mod.load("alpha")
    assert cfg.limits.max_same_file == 3 and cfg.limits.verify_cpus == "6" and cfg.billing.max_parallel == 3
    assert config_mod.load_global().max_agents_total == 4
    assert snapshot() == before and not copies()


@pytest.mark.parametrize("extra", ["limits:\n  no_such_key: 1\n", "limits: {max_merging: 2, max_mergin: 2}\n"])
def test_an_unknown_key_is_still_an_error(home, extra):
    paths.project_config("alpha").write_text(f"project: {{repo: {home}}}\n{extra}")
    with pytest.raises(ValueError, match="unknown LimitsConfig keys"):
        config_mod.load("alpha")
    paths.global_config().write_text("tick_secs: 3\n")
    with pytest.raises(ValueError, match="unknown GlobalConfig keys"):
        config_mod.load_global()


# ------------------------------------------------------------------ the files
def test_a_command_cleans_the_files_once(home, capsys):
    project = paths.project_config("alpha")
    old = {p.name: p.read_bytes() for p in (project, paths.global_config())}
    env = paths.project_env("alpha")
    env.write_text("max_merging=9\n")
    env.chmod(0)  # reading or copying it would fail
    assert cli.main(["get", "projects", "-o", "json"]) == 0
    out, err = capsys.readouterr()
    json.loads(out)  # nothing of it on stdout
    assert paths.global_config().read_text() == MACHINE_AFTER
    gone = ("warn_quiet_min", "warn_no_change_min", "tick_seconds", "remote_sync_minutes", "routing:", "builder: {")
    assert project.read_bytes() == b"".join(
        line for line in old["alpha.yaml"].splitlines(True) if not any(k in line.decode() for k in gone))
    assert {p.name.split("-", 1)[1].split("__")[-1]: p.read_bytes() for p in copies()} == old
    machine, alpha = err.splitlines()
    assert "koi.yaml" in machine and str(copies()[0].parent) in machine
    assert "removed defaults.limits.max_background; " in machine
    assert "tick_seconds was 3, now always 5" in machine and "defaults.limits.max_merging was 4, now always 2" in machine
    assert "limits.warn_no_change_min was 45, now always 20" in alpha and "warn_quiet_min was" not in alpha
    assert 'models.routing.builder.medium was "large", now "medium"' in alpha
    env.chmod(0o600)
    assert env.read_text() == "max_merging=9\n"
    before, count = snapshot(), len(copies())
    assert cli.main(["get", "projects"]) == 0
    assert capsys.readouterr().err == "" and snapshot() == before and len(copies()) == count
    assert config_mod.load("alpha").limits.run_timeout_min == 60


@pytest.mark.parametrize("command", ["smoke", "doctor"])
def test_commands_that_only_look_change_nothing(home, capsys, command):
    before = snapshot()
    code = cli.main([command])
    out, err = capsys.readouterr()
    assert snapshot() == before and not copies() and "no longer has" not in err
    if command == "smoke":
        assert code == 0 and json.loads(out) == {"projects": {"alpha": "ok"}}


def test_not_inside_kai(home, monkeypatch, capsys):
    from koi.kai import inside

    monkeypatch.setattr(inside, "inside", lambda: True)
    before = snapshot()
    cli.main(["get", "projects"])
    assert snapshot() == before


def test_koi_up_writes_it_in_the_event_log_too(home, monkeypatch, capsys):
    monkeypatch.setattr("koi.commands.daemon.cmd_up", lambda args: 0)
    assert cli.main(["up"]) == 0
    said = [e["message"] for e in Store(paths.project_db("alpha")).events_of_kind("settings_removed")]
    assert len(said) == 2 and sorted(f"koi: {m}" for m in said) == sorted(capsys.readouterr().err.splitlines())


def test_a_file_without_removed_keys_is_not_touched(home, capsys):
    paths.global_config().write_text("# max_merging: 4\ndashboard: false\n")
    before = snapshot()[paths.global_config()]
    removed_settings.clean_files()
    assert snapshot()[paths.global_config()] == before and len(copies()) == 1  # the project file's


def test_one_line_mappings_and_emptied_sections(home, capsys):
    f = paths.project_config("alpha")
    f.write_bytes(b"project: {repo: /x}\r\nlimits: { max_same_file: 3, max_merging: 2 }   # mine\r\ngit: {push: false}\r\n")
    paths.global_config().write_text("defaults: {limits: {max_merging: 2}, billing: {max_parallel: 3}}\n")
    removed_settings.clean_files()
    assert f.read_bytes() == \
        b"project: {repo: /x}\r\nlimits: { max_same_file: 3 }                   # mine\r\ngit: {push: false}\r\n"
    assert paths.global_config().read_text() == "defaults: {billing: {max_parallel: 3}}\n"
    f.write_text("project: {repo: /x}\n# before\nlimits:\n  max_merging: 2\n# after\n")
    removed_settings.clean_files()
    assert f.read_text() == "project: {repo: /x}\n# before\n# after\n"


def test_a_file_koi_cannot_edit_loads_and_is_named(home, capsys):
    f = paths.project_config("alpha")
    text = "project: {repo: /x}\nlimits: &mine\n  max_merging: 4\n  max_same_file: 1\n"
    f.write_text(text)
    paths.global_config().unlink()
    removed_settings.clean_files()
    err = capsys.readouterr().err
    assert str(f) in err and "by hand" in err and "limits.max_merging was 4, now always 2" in err
    assert f.read_text() == text and not copies()
    assert config_mod.load("alpha").limits.max_same_file == 1


@pytest.mark.parametrize("fails", ["backup", "atomic_write", "shutil.copyfileobj"])
def test_a_file_koi_cannot_write_stays_whole(home, monkeypatch, capsys, fails):
    def refuse(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(f"koi.filewrite.{fails}", refuse)
    before = snapshot()
    for _ in range(2):  # every command tries again, and must not leave a copy each time
        removed_settings.clean_files()
        assert snapshot() == before and capsys.readouterr().err.count("by hand") == 2
        assert not copies()


def test_no_copy_when_the_folder_is_read_only(home, monkeypatch, capsys):
    monkeypatch.setattr(removed_settings.os, "access", lambda *a: False)
    removed_settings.clean_files()
    assert not copies() and capsys.readouterr().err.count("by hand") == 2


def test_a_link_stays_a_link(home):
    real = home / "dotfiles.yaml"
    real.write_text("tick_seconds: 5\ndashboard: false\n")
    paths.global_config().unlink()
    paths.global_config().symlink_to(real)
    removed_settings.clean_files()
    assert paths.global_config().is_symlink() and real.read_text() == "dashboard: false\n"


def test_two_koi_at_once_and_broken_files(home, capsys):
    before = snapshot()
    with upkeep_lock.hold("removed-settings"):
        removed_settings.clean_files()
    assert snapshot() == before and capsys.readouterr().err == ""
    paths.global_config().write_text("limits: [max_merging\n")  # loading reports it, this step does not
    removed_settings.clean_files()
    assert "koi.yaml" not in capsys.readouterr().err


def test_the_fixed_values_are_the_old_defaults():
    assert (fixed_values.TICK_SECONDS, fixed_values.REMOTE_SYNC_MINUTES, fixed_values.MAX_BACKGROUND,
            fixed_values.MAX_MERGING, fixed_values.WARN_QUIET_MIN, fixed_values.WARN_NO_CHANGE_MIN) == (5, 5, 2, 2, 10, 20)


def test_yaml_editor_is_only_trusted_after_a_check(home, monkeypatch, capsys):
    """An edit that would change anything else is refused by the editor's own check."""
    monkeypatch.setattr(yamledit.yamlflow, "without", lambda text, path: "{max_same_file: 99}")
    f = paths.project_config("alpha")
    text = f"project: {{repo: {home}}}\nlimits: {{max_same_file: 1, max_merging: 2}}\n"
    f.write_text(text)
    removed_settings.clean_files()
    assert f.read_text() == text and "by hand" in capsys.readouterr().err


RETRY_KEYS = {"max_attempts": 5, "max_bounces": 7, "max_conflict_retries": 9, "max_replans": 4, "max_resolver_runs": 0,
              "conflict_resolver": False, "learn_turns": False, "max_turns_cap": 90}


def test_the_retry_turn_and_resolver_keys_leave_old_files(home, capsys):
    f = paths.project_config("alpha")
    f.write_text(f"project: {{repo: {home}}}\nlimits:\n" + "".join(f"  {k}: {json.dumps(v)}\n" for k, v in RETRY_KEYS.items())
                 + "  max_same_file: 2\n")
    assert config_mod.load("alpha").limits.max_same_file == 2  # loads before anything is cleaned
    removed_settings.clean_files()
    assert yaml.safe_load(f.read_text())["limits"] == {"max_same_file": 2}
    err = capsys.readouterr().err
    assert "limits.max_bounces was 7, now always 3" in err and "limits.conflict_resolver was false, now always true" in err
    assert "limits.max_turns_cap was 90, now always 3x the role's built-in turns" in err


def test_the_old_defaults_of_those_keys_lose_nothing():
    _, edits = clean({"limits": {"max_attempts": 2, "max_bounces": 3, "max_conflict_retries": 3, "max_replans": 1,
                                 "max_resolver_runs": 3, "conflict_resolver": True, "learn_turns": True, "max_turns_cap": 0}})
    assert len(edits) == 8 and [e.lost for e in edits] == [""] * 8


# ------------------------------------------------------------------ the limits of a role (T-623)
def test_a_role_limit_that_was_not_the_default_is_named():
    _, edits = clean({"roles": {"builder": {"max_parallel": 4, "max_turns": 80}, "uiux": {"max_parallel": 0},
                                "resolver": {"max_parallel": 2, "max_turns": 50}, "writer": {"max_turns": 9}}})
    learned = "turns are the floor of the learned cap (a stage's max_turns still counts)"
    assert [e.lost for e in edits] == [
        "roles.builder.max_parallel was 4, now only billing.max_parallel limits it",
        "roles.uiux.max_parallel was 0, now only billing.max_parallel limits it",
        "roles.resolver.max_parallel was 2, now always 1",
        f"roles.builder.max_turns was 80, now koi's own 60 {learned}",
        "roles.resolver.max_turns was 50, now always 30",
        f"roles.writer.max_turns was 9, now koi's own 60 {learned}",
    ]


def test_the_old_default_limits_of_a_role_lose_nothing():
    old = {"builder": (2, 60), "uiux": (1, 30), "reviewer": (2, 25), "resolver": (1, 30), "architect": (1, 60),
           "writer": (1, 60)}
    data, edits = clean({"roles": {r: {"max_parallel": p, "max_turns": t} for r, (p, t) in old.items()}})
    assert data == {} and [e.lost for e in edits] == [""] * 12


def test_the_one_line_form_of_the_old_template_is_cleaned(home, capsys):
    f = paths.project_config("alpha")
    f.write_text(f"project: {{repo: {home}}}\nroles:\n  builder: {{ model: opus, max_parallel: 1 }}   # mine\n"
                 "  uiux: {max_turns: 30}\n")
    assert config_mod.load("alpha").roles["builder"].model == "opus"  # loads before anything is cleaned
    removed_settings.clean_files()
    lines = f.read_text().splitlines()
    assert len(lines) == 3 and lines[:2] == [f"project: {{repo: {home}}}", "roles:"]
    assert lines[2].startswith("  builder: { model: opus }") and lines[2].endswith("# mine")
    assert "roles.builder.max_parallel was 1, now only billing.max_parallel limits it" in capsys.readouterr().err


# ------------------------------------------------------------------ releases, pull requests and branches (T-624)
GIT_KEYS = {"release_every": 9, "release_idle_blocked_hours": 0, "release_max_wait_days": 7.5, "release_debounce_minutes": 0,
            "release_ask_model": False, "open_pr": False, "verify_related_first": False, "delete_merged_branch": False,
            "integrate_early": False, "commit_identity": "koi-author"}
ADA, BO = "Ada <ada@example.com>", "Bo <bo@example.com>"


def test_the_release_and_branch_keys_leave_old_files(home, capsys):
    f = paths.project_config("alpha")
    f.write_text(f"project: {{repo: {home}}}\ngit:\n" + "".join(f"  {k}: {json.dumps(v)}\n" for k, v in GIT_KEYS.items())
                 + "  push: false\n")
    assert config_mod.load("alpha").git.push is False  # loads before anything is cleaned
    removed_settings.clean_files()
    assert yaml.safe_load(f.read_text())["git"] == {"push": False}
    err = capsys.readouterr().err
    assert "git.release_every was 9, now always 5" in err and "git.open_pr was false, now always true" in err
    assert 'git.commit_identity was "koi-author", now who asked for a ticket is the author and koi the co-author' in err


def test_the_old_defaults_of_the_git_keys_lose_nothing():
    old = {**dict.fromkeys(GIT_KEYS, True), "release_every": 5, "release_idle_blocked_hours": 24,
           "release_max_wait_days": 3, "release_debounce_minutes": 10, "commit_identity": "human-author"}
    data, edits = clean({"git": old})
    assert data == {} and len(edits) == 10 and [e.lost for e in edits] == [""] * 10


# what a project file and the `git` section of koi.yaml held, and the `co_author` that then counts for the project
IDENTITIES = [
    ({"commit_identity": "off"}, {}, "off"),
    ({"commit_identity": False}, {}, "off"),  # an unquoted `off`
    ({"commit_identity": "off", "co_author": ADA}, {}, "off"),  # wins over a name in the same file
    ({"commit_identity": "human-author", "co_author": ADA}, {}, ADA),
    ({"commit_identity": "human-author", "co_author": "off"}, {}, "off"),
    ({"commit_identity": "koi-author"}, {}, None),
    ({}, {"commit_identity": "off"}, "off"),
    ({}, {"commit_identity": "off", "co_author": ADA}, "off"),
    ({"commit_identity": "human-author"}, {"commit_identity": "off"}, None),
    ({"commit_identity": "koi-author"}, {"commit_identity": "off"}, None),
    ({"commit_identity": "human-author"}, {"co_author": "off"}, None),
    ({"commit_identity": "human-author"}, {"commit_identity": "off", "co_author": ADA}, ADA),
    ({"commit_identity": "human-author", "co_author": BO}, {"commit_identity": "off"}, BO),
    ({"commit_identity": "human-author"}, {"co_author": ADA}, ADA),  # nothing to override: no null over the name
    ({"commit_identity": "off"}, {"commit_identity": "human-author", "co_author": ADA}, "off"),
    ({"co_author": BO}, {"commit_identity": "off"}, "off"),  # the name never counted and must not start to
    ({"co_author": None}, {"commit_identity": "off"}, "off"),
    ({"co_author": BO}, {"co_author": "off"}, BO),
]


def _identity_files(home, own, above):
    def text(d):
        return "".join(f"{k}: {'off' if v is False else json.dumps(v)}\n" for k, v in d.items())

    def section(d, pad):
        return "".join(pad + line for line in text({"push": False, **d}).splitlines(True))

    paths.project_config("alpha").write_text(f"project: {{repo: {home}}}\ngit:\n{section(own, '  ')}")
    paths.global_config().write_text(f"defaults:\n  git:\n{section(above, '    ')}")


@pytest.mark.parametrize("own, above, counts", IDENTITIES)
def test_who_authors_commits_is_the_same_before_and_after_the_files_are_cleaned(home, capsys, own, above, counts):
    _identity_files(home, own, above)
    assert config_mod.load("alpha").git.co_author == counts  # before: only read
    removed_settings.clean_files()
    assert "by hand" not in capsys.readouterr().err
    assert config_mod.load("alpha").git.co_author == counts
    for f in (paths.project_config("alpha"), paths.global_config()):
        assert "commit_identity" not in f.read_text()
    before = snapshot()
    removed_settings.clean_files()
    assert snapshot() == before and capsys.readouterr().err == ""


def test_a_moved_identity_is_named(home, capsys):
    _identity_files(home, {"commit_identity": "human-author"}, {"commit_identity": "off", "co_author": ADA})
    removed_settings.clean_files()
    machine, alpha = capsys.readouterr().err.splitlines()
    assert f'defaults.git.commit_identity was "off", now defaults.git.co_author is "off" (it was "{ADA}")' in machine
    assert f'git.commit_identity was "human-author", now git.co_author is "{ADA}": people stay the authors here' in alpha


@pytest.mark.parametrize("own, counts", [({"commit_identity": "human-author"}, None), ({"co_author": BO}, "off")])
def test_the_project_waits_when_koi_yaml_cannot_be_edited(home, capsys, own, counts):
    """The two files only mean the same as before together."""
    _identity_files(home, own, {})
    paths.global_config().write_text("defaults: {git: {commit_identity: off}}\n")
    before = snapshot()
    removed_settings.clean_files()
    assert snapshot() == before and capsys.readouterr().err.count("by hand") == 2
    assert config_mod.load("alpha").git.co_author == counts


# ------------------------------------------------------------------ the removed `models` sections
@pytest.mark.parametrize("models", ["models:\n  routing:\n    uiux:\n      large: medium\n",
                                    "models: {routing: {uiux: {large: medium}}}\n",
                                    "models:\n  small: haiku\n  routing: {uiux: {large: medium}}\n"])
def test_a_routing_equal_to_the_built_in_table_loses_nothing(home, capsys, models):
    path = paths.project_config("alpha")
    path.write_text(f"project: {{repo: {home}}}\n{models}")
    paths.global_config().write_text("")
    assert config_mod.load("alpha").models.start_tier("uiux", "large", "normal") == 1
    removed_settings.clean_files()
    assert "routing:" not in path.read_text() and config_mod.load("alpha").models.small == "haiku"
    err = capsys.readouterr().err
    assert "removed models.routing" in err and "was" not in err


def _lost(models, above=None):
    return [line for e in removed_settings.clean({"models": models}, above=above)[1] for line in e.lost.split("; ") if line]


def test_each_other_cell_is_named_with_both_values():
    routing = {"uiux": {"large": "medium", "small": "large"}, "builder": {"medium": "medium", "large": "large"},
               "reviewer": {"large": "medium"}}
    assert _lost({"routing": routing}) == [
        'models.routing.uiux.small was "large", now "small"',
        'models.routing.builder.medium was "medium", now "large" for sensitive tickets',
        'models.routing.reviewer.large was "medium", now "large"']


def test_routing_is_compared_with_the_quality_bias_in_force():
    routing = {"routing": {"builder": {"large": "medium"}}}
    cost = {"defaults": {"models": {"quality_bias": "cost"}}}
    assert _lost(routing, above=cost) == []
    assert _lost({**routing, "quality_bias": "quality"}, above=cost) == ['models.routing.builder.large was "medium", now "large"']


def test_effort_learning_and_escalation():
    assert _lost({"effort": {"builder": {"small": "low", "bug": "max"}}, "default_complexity": "large",
                  "learning": {"enabled": False, "min_samples": 5, "half_life_days": 30.0, "max_worse": 0.2},
                  "escalate": False, "escalate_after": 2}) == [
        'models.effort.builder.bug was "max", now "high"',
        "models.learning.enabled was false, now true",
        "models.learning.max_worse was 0.2, now 0.1",
        'models.default_complexity was "large", now always "medium"',
        "models.escalate was false, now always true"]


def test_the_quality_bias_of_koi_yaml_counts_for_a_project_file(home, capsys):
    paths.global_config().write_text("defaults:\n  models: {quality_bias: cost}\n")
    paths.project_config("alpha").write_text(f"project: {{repo: {home}}}\nmodels:\n  routing: {{builder: {{large: medium}}}}\n")
    removed_settings.clean_files()
    assert "was" not in capsys.readouterr().err


BILLING_KEYS = {"pace_week_full": 0.02, "pace_week_slow": 0.3, "pace_resume_margin": 5, "slow_band": 0.1, "warn_at": 0.5}


def test_the_pacing_runner_and_fallback_keys_leave_old_files(home, capsys):
    """Also under `defaults:`, next to the billing keys that stay."""
    section = {"billing": {"max_parallel": 3, "reserve_for_me": 0.2, **BILLING_KEYS},
               "runner": {"cpus": "1", "tool_check_paid": True}, "fallback_max_complexity": "large"}
    paths.global_config().write_text(yaml.safe_dump({"defaults": section}))
    paths.project_config("alpha").write_text(yaml.safe_dump({"project": {"repo": str(home)}, **section}))
    before = config_mod.load("alpha")
    removed_settings.clean_files()
    err = capsys.readouterr().err
    assert config_mod.load("alpha") == before and before.billing.max_parallel == 3 and before.billing.reserve_for_me == 0.2
    left = {"billing": {"max_parallel": 3, "reserve_for_me": 0.2}, "runner": {"cpus": "1"}}
    assert yaml.safe_load(paths.global_config().read_text()) == {"defaults": left}
    assert yaml.safe_load(paths.project_config("alpha").read_text()) == {"project": {"repo": str(home)}, **left}
    for at in ("defaults.", " "):
        assert f"{at}billing.pace_resume_margin was 5, now always 2" in err
        assert f"{at}billing.slow_band was 0.1, now always 0.2" in err
        assert f"{at}runner.tool_check_paid was true, now always off: koi never pays for a test prompt" in err
        assert f'{at}fallback_max_complexity was "large", now always "small"' in err


def test_the_old_defaults_of_the_pacing_keys_lose_nothing():
    _, edits = clean({"billing": {"pace_week_full": 0.05, "pace_week_slow": 0.1, "pace_resume_margin": 2,
                                  "slow_band": 0.2, "warn_at": 0.8},
                      "runner": {"tool_check_paid": False}, "fallback_max_complexity": "small"})
    assert len(edits) == 7 and not any(e.lost for e in edits)


@pytest.mark.parametrize("raw,above,said", [
    ({"code": {"max_test_file_lines": 800}}, None, ""),  # twice the default 400: nothing changes
    ({"code": {"max_test_file_lines": 500}}, None, "was 500, test files are now twice code.max_file_lines (400): 800"),
    ({"code": {"max_file_lines": 300, "max_test_file_lines": 800}}, None, "(300): 600"),
    ({"code": {"max_test_file_lines": 800}}, {"code": {"max_file_lines": 500}}, "(500): 1000"),
    ({"code": {"max_file_lines": 0, "max_test_file_lines": 800}}, None, "without a limit"),
])
def test_the_old_test_file_limit_is_named_when_it_differs(raw, above, said):
    out, (edit,) = clean(raw, above={"defaults": above} if above else None)
    assert "max_test_file_lines" not in out.get("code", {})
    assert (said in edit.lost) if said else edit.lost == ""


def test_keys_of_the_brain_size_mcp_skill_and_local_cleanup_go():
    raw = {"brain": {"max_note_lines": 40, "max_context_bytes": 1, "append_only": ["Log.md"], "skeleton": False},
           "code": {"max_unrelated_lines": 0},
           "mcp": {"health_interval_min": 0, "health_cache_s": 1, "health_timeout_s": 1, "health_slow_ms": 1,
                   "health_on_down": "fail"},
           "skills": {"design_guide": False}, "local": {"wire_api": "chat"}}
    out, edits = clean(raw)
    assert out == {}
    assert len(edits) == 13 - 1 and all(e.lost for e in edits)  # the 13th is code.max_test_file_lines, above
    assert "local.wire_api was \"chat\", now always \"responses\"" in [e.lost for e in edits]
    assert "brain.max_context_bytes was 1, now always without a limit: every map note goes into a run" in [e.lost for e in edits]


OLD_MACHINE = {"dashboard_image": "mine:1", "dashboard_device_days": 90, "backup_keep": 30, "home_max_gb": 20}
OLD_SECTIONS = {"sweep": {"reruns": 1, "interval_h": 2}, "auto_ideas": {"max_open": 3, "max_per_day": 1, "outcome_streak": 9},
                "jobs": {"enabled": False}}


def test_the_dashboard_backup_sweep_and_idea_keys_leave_old_files(home, capsys):
    paths.global_config().write_text(yaml.safe_dump({"dashboard": False, **OLD_MACHINE, "defaults": OLD_SECTIONS}))
    paths.project_config("alpha").write_text(yaml.safe_dump({"project": {"repo": str(home)}, **OLD_SECTIONS}))
    before = config_mod.load("alpha"), config_mod.load_global()
    removed_settings.clean_files()
    err = capsys.readouterr().err
    assert (config_mod.load("alpha"), config_mod.load_global()) == before
    off = {"jobs": {"disabled": list(jobs.REGISTRY)}}
    assert yaml.safe_load(paths.global_config().read_text()) == {"dashboard": False, "defaults": off}
    assert yaml.safe_load(paths.project_config("alpha").read_text()) == {"project": {"repo": str(home)}, **off}
    assert "backup_keep was 30, now always 7: koi makes a backup every day and deletes older ones" in err
    assert "home_max_gb was 20, now always without a size limit" in err and "dashboard_device_days was 90, now always 30" in err
    assert "defaults.sweep.reruns was 1, now always 3" in err and " auto_ideas.max_open was 3, now always 10" in err


def test_the_old_defaults_of_those_keys_lose_nothing_either():
    _, edits = clean({"dashboard_image": "koi-dash:latest", "dashboard_device_days": 30, "backup_keep": 7, "home_max_gb": 0.0,
                      "defaults": {"sweep": {"reruns": 3, "interval_h": 12.0}, "jobs": {"enabled": True},
                                   "auto_ideas": {"max_open": 10, "max_per_day": 5, "outcome_streak": 3}}}, machine=True)
    assert len(edits) == 10 and not any(e.lost for e in edits)
