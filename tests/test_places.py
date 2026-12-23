import pytest

from koi import places, settings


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
