import pytest

from koi import cli, paths, places, projects, settings, textfmt


def test_every_setting_has_a_known_place():
    for s in settings.all_settings():
        assert places.place_of(s.key, s.group) in places.PLACES, s.key


def test_place_mapping():
    def of(key):
        s = settings.find(key)
        return places.place_of(s.key, s.group)

    assert of("git.verify_command") == of("commands.check") == "commands"
    assert of("git.auto_merge") == of("git.release") == "gates"
    assert of("GITHUB_TOKEN") == of("ANTHROPIC_API_KEY") == "data"
    assert of("data.remote") == of("runner.mounts") == of("runner.mounts_rw") == of("runner.mount_copy_max_mb") == "data"
    assert of("runner.kind") == "koi"
    assert of("brain.enabled") == of("knowledge.sources") == "knowledge"
    assert of("skills.roles") == "tools"
    assert of("git.push") == of("billing.mode") == "koi"
    assert places.place_of("commands.deploy", "general") == "commands"
    assert not [s for s in settings.all_settings() if places.place_of(s.key, s.group) == "rules"]


@pytest.mark.parametrize("check,verify,ci,expected", [
    ("", "make test", True, "koi ci-check"),
    ("", "make test", False, "make test"),
    (None, "", False, ""),
    ("off", "make test", True, ""),
    ("make full", "make test", True, "make full"),
    ("", "off", False, ""),
])
def test_effective_check_command(check, verify, ci, expected):
    assert places.effective_check_command(check, verify, lambda: ci) == expected


def test_effective_check_command_survives_a_failing_detector():
    def boom():
        raise OSError("unreadable")

    assert places.effective_check_command("", "make test", boom) == "make test"


def test_detected(tmp_path):
    key, default = "commands.check", "built-in default"
    assert places.detected(tmp_path, key, "", default, "make test") == ("make test", "detected")
    assert places.detected(tmp_path, key, "", default) == ("", default)
    assert places.detected(tmp_path / "gone", key, "", default, "make test") == ("", default)
    assert places.detected(None, key, "", default, "make test") == ("", default)
    assert places.detected(tmp_path, key, "", "project", "make test") == ("", "project")
    assert places.detected(tmp_path, "git.push", True, default, "make test") == (True, default)


# ------------------------------------------------------------------ koi config ls
@pytest.fixture
def demo(repo, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    projects.init_project(repo, "demo")
    monkeypatch.chdir(repo)
    return repo


def listed(capsys, *args):
    assert cli.main(["config", "ls", *args]) == 0
    return capsys.readouterr().out


def keys(out):
    return {ln.split()[0] for ln in out.splitlines() if "." in ln.split(" ")[0]}


def test_fresh_project_shows_a_handful_and_counts_the_rest(demo, capsys):
    out = listed(capsys)
    assert keys(out) == {"project.repo", "limits.max_same_file", "git.work_branch", "git.release_branch"}
    assert "Data:" not in out and "Knowledge:" not in out  # empty places are left out
    hidden = int(out.splitlines()[-1].split()[0])
    assert out.splitlines()[-1].endswith("more at default: koi config ls -a")
    assert hidden + len(keys(out)) == len(settings.all_settings(None))


def test_a_changed_key_appears_with_default_and_origin(demo, capsys):
    settings.set_value("project", "demo", "limits.max_bounces", "5")
    settings.set_value("global_default", None, "billing.pace", "even")  # same as the default: still a choice
    out = listed(capsys)
    row = next(ln.split() for ln in out.splitlines() if ln.startswith("limits.max_bounces"))
    assert row[1:4] == ["5", "3", "project"] and "APPLIES" not in out


def test_value_equal_to_default_set_by_hand_is_a_choice(demo, capsys):
    settings.set_value("global_default", None, "limits.max_attempts", "2")
    path = paths.project_config("demo")
    path.write_text(path.read_text().replace("  max_attempts: 2\n", ""))
    row = next(ln for ln in listed(capsys).splitlines() if ln.startswith("limits.max_attempts"))
    assert "machine-wide" in row


@pytest.mark.parametrize("columns", ["80", "120"])
@pytest.mark.parametrize("args", [(), ("-a",)])
def test_no_line_is_too_wide(demo, capsys, monkeypatch, columns, args):
    monkeypatch.setattr(textfmt, "width", lambda: int(columns))
    settings.set_value("project", "demo", "limits.max_bounces", "5")
    out = listed(capsys, *args)
    assert max(map(len, out.splitlines())) <= int(columns)
    assert ("WHERE" in out) == (not args and columns == "120")
