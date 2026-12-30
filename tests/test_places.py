import pytest

from koi import cli, paths, places, projects, settings, settings_registry, textfmt


def test_every_setting_has_a_known_place():
    for s in settings_registry.all_settings():
        assert places.place_of(s.key, s.group) in places.PLACES, s.key


def test_place_mapping():
    def of(key):
        s = settings.find(key)
        return places.place_of(s.key, s.group)

    assert of("commands.verify") == "commands"
    assert of("git.auto_merge") == of("git.release") == "gates"
    assert of("GITHUB_TOKEN") == of("ANTHROPIC_API_KEY") == "data"
    assert of("data.remote") == of("runner.mounts") == of("runner.mounts_rw") == of("runner.mount_copy_max_mb") == "data"
    assert of("runner.kind") == "koi"
    assert of("brain.enabled") == of("knowledge.sources") == "knowledge"
    assert of("skills.roles") == "tools"
    assert of("git.push") == of("billing.mode") == "koi"
    assert places.place_of("commands.deploy", "general") == "commands"
    assert not [s for s in settings_registry.all_settings() if places.place_of(s.key, s.group) == "rules"]


# ------------------------------------------------------------------ koi get config
@pytest.fixture
def demo(repo, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    projects.init_project(repo, "demo")
    monkeypatch.chdir(repo)
    return repo


def listed(capsys, *args):
    assert cli.main(["get", "config", *args]) == 0
    return capsys.readouterr().out


def keys(out):
    return {ln.split()[0] for ln in out.splitlines() if "." in ln.split(" ")[0]}


def test_fresh_project_shows_a_handful_and_counts_the_rest(demo, capsys):
    out = listed(capsys)
    assert keys(out) == {"project.repo", "limits.max_same_file", "git.work_branch", "git.release_branch"}
    assert "Data:" not in out and "Knowledge:" not in out  # empty places are left out
    hidden = int(out.splitlines()[-1].split()[0])
    assert out.splitlines()[-1].endswith("more at default: koi get config -a")
    assert hidden + len(keys(out)) == len(settings_registry.all_settings(None))


def test_a_changed_key_appears_with_default_and_origin(demo, capsys):
    settings.set_value("project", "demo", "limits.max_same_file", "5")
    settings.set_value("global_default", None, "billing.pace", "even")  # same as the default: still a choice
    out = listed(capsys)
    row = next(ln.split() for ln in out.splitlines() if ln.startswith("limits.max_same_file"))
    assert row[1:4] == ["5", "3", "project"] and "APPLIES" not in out


def test_value_equal_to_default_set_by_hand_is_a_choice(demo, capsys):
    settings.set_value("global_default", None, "limits.run_timeout_min", "45")
    path = paths.project_config("demo")
    path.write_text(path.read_text().replace("  run_timeout_min: 45\n", ""))
    row = next(ln for ln in listed(capsys).splitlines() if ln.startswith("limits.run_timeout_min"))
    assert "machine-wide" in row


@pytest.mark.parametrize("columns", ["80", "120"])
@pytest.mark.parametrize("args", [(), ("-a",)])
def test_no_line_is_too_wide(demo, capsys, monkeypatch, columns, args):
    monkeypatch.setattr(textfmt, "width", lambda: int(columns))
    settings.set_value("project", "demo", "limits.max_same_file", "5")
    out = listed(capsys, *args)
    assert max(map(len, out.splitlines())) <= int(columns)
    assert ("WHERE" in out) == (not args and columns == "120")
