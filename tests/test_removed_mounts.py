"""`runner.mounts_rw` is gone (T-626): no mount gets writable by the update, before and after the files were cleaned."""

import subprocess

import pytest
import yaml

from removed_helpers import dump

from koi import config as config_mod, mounts, paths, projects, removed_checked, removed_settings, yamledit

RW, RO = {"path": "/data/b", "mode": "rw"}, {"path": "/data/b", "mode": "ro"}


@pytest.fixture
def files(tmp_path):
    paths.projects_config_dir().mkdir(parents=True)

    def write(runner=None, defaults=None, **extra):
        own = {"project": {"name": "demo", "repo": str(tmp_path)}, **extra, **({"runner": runner} if runner else {})}
        paths.project_config("demo").write_text(dump(own))
        paths.global_config().write_text(dump({"defaults": {"runner": defaults}} if defaults else {}))
    return write


def loaded():
    return config_mod.load("demo", with_secrets=False).runner.mounts


def in_file():
    return (yaml.safe_load(paths.project_config("demo").read_text()).get("runner") or {})


@pytest.mark.parametrize("own, defaults, counts, said", [
    ({"mounts": [RW, "/x"], "mounts_rw": True}, None, [RW, "/x"], "removed runner.mounts_rw"),
    ({"mounts": [RW, "/x"]}, None, [RO, "/x"], "/data/b was rw without runner.mounts_rw: true"),
    ({"mounts": [RW], "mounts_rw": False}, None, [RO], "/data/b was rw without"),
    ({"mounts": [RW], "mounts_rw": "true"}, None, [RO], "/data/b was rw without"),  # text never counted
    ({"mounts": [RW]}, {"mounts_rw": True}, [RO], "/data/b was rw without"),  # a machine-wide key never counted
    ({"mounts_rw": True}, {"mounts": [RW]}, [RO], "always mounted read-only: /data/b"),
    ({"cpus": "1"}, {"mounts": [RW]}, [RO], ""),  # was read-only already
    ({"mounts": ["/x"], "mounts_rw": True}, {"mounts": [RW]}, ["/x"], "removed runner.mounts_rw"),
])
def test_what_is_writable_before_and_after_the_files_are_cleaned(files, capsys, own, defaults, counts, said):
    files(own, defaults)
    assert loaded() == counts
    removed_settings.clean_files()
    err = capsys.readouterr().err
    assert said in err and (said or not err)
    assert loaded() == counts and "mounts_rw" not in in_file()
    removed_settings.clean_files()
    assert loaded() == counts and capsys.readouterr().err == ""


def test_entries_over_several_lines_are_edited_too(files, capsys):
    files()
    f = paths.project_config("demo")
    f.write_text(f"project: {{repo: {f.parent}}}\nrunner:\n  mounts:\n    - path: /data/b\n      mode: rw\n    - /x\n"
                 "  cpus: '1'  # mine\n")
    removed_settings.clean_files()
    assert in_file() == {"mounts": [RO, "/x"], "cpus": "1"} and "  cpus: '1'  # mine\n" in f.read_text()
    assert loaded() == [RO, "/x"] and "by hand" not in capsys.readouterr().err


def test_rw_written_after_the_step_counts(files, capsys):
    files({"mounts": ["/x"]})
    removed_settings.clean_files()
    files({"mounts": [RW]})
    removed_settings.clean_files()
    assert loaded() == in_file()["mounts"] == [RW] and capsys.readouterr().err == ""


def test_rw_written_by_hand_in_a_project_koi_just_created_counts(tmp_path, capsys):
    repo = tmp_path / "demo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    projects.init_project(repo, "demo")
    f = paths.project_config("demo")
    f.write_text(yamledit.set_value(f.read_text(), "runner.mounts", [RW]))  # before any other koi command
    before = f.read_text()
    assert loaded() == [RW]
    for _ in range(2):
        removed_settings.clean_files()
        assert loaded() == [RW] and f.read_text() == before and capsys.readouterr().err == ""


def test_creating_a_project_does_not_vouch_for_the_others(files, tmp_path):
    files({"mounts": [RW]})
    (tmp_path / "new").mkdir()
    subprocess.run(["git", "init", "-q", str(tmp_path / "new")], check=True)
    projects.init_project(tmp_path / "new", "new")
    assert removed_checked.names() == {"new"} and loaded() == [RO]


@pytest.mark.parametrize("old", [{"runner": {"mounts": [RW], "mounts_rw": False}},
                                 {"runner": {"mounts": [RW]}, "billing": {"pace_resume_margin": 2}}])
def test_an_old_copy_put_back_after_the_step_is_checked_again(files, old):
    files({"mounts": ["/x"]})
    removed_settings.clean_files()
    files(**old)
    assert loaded() == [RO]
    removed_settings.clean_files()
    assert loaded() == in_file()["mounts"] == [RO]


def test_a_deleted_project_that_comes_back_is_checked_again(files):
    files({"mounts": ["/x"]})
    removed_settings.clean_files()
    assert removed_checked.names() == {"demo"}
    paths.project_config("demo").unlink()
    removed_settings.clean_files()
    files({"mounts": [RW]})
    assert removed_checked.names() == set() and loaded() == [RO]


@pytest.mark.parametrize("fails", ["the layout", "the disk"])
def test_a_file_koi_cannot_edit_keeps_its_mounts_read_only(files, monkeypatch, capsys, fails):
    files({"mounts": [RW]})
    f = paths.project_config("demo")
    if fails == "the disk":
        def refuse(*a, **k):
            raise OSError("disk full")
        monkeypatch.setattr("koi.filewrite.backup", refuse)
    else:
        f.write_text(f"project: {{repo: {f.parent}}}\nrunner: &r\n  mounts: [{{path: /data/b, mode: rw}}]\n")
    before = f.read_text()
    for _ in range(2):
        removed_settings.clean_files()
        assert "by hand" in capsys.readouterr().err
        assert f.read_text() == before and loaded() == [RO] and not removed_checked.names()


def test_without_the_list_koi_only_gets_stricter(files):
    files({"mounts": ["/x"]})
    removed_settings.clean_files()
    files({"mounts": [RW]})
    paths.checked_projects_file().unlink()
    assert loaded() == [RO]


def test_an_old_copy_koi_cannot_edit_loses_its_trust(files):
    """One edit may work and another not: the file must not count as clean then."""
    files({"mounts": ["/x"]})
    removed_settings.clean_files()
    f = paths.project_config("demo")
    f.write_text(f"project: {{repo: {f.parent}}}\nrunner: &r\n  mounts: [{{path: /data/b, mode: rw}}]\n"
                 "billing:\n  pace_resume_margin: 2\n")
    for _ in range(2):
        removed_settings.clean_files()
        assert loaded() == [RO] and not removed_checked.names()
    assert "pace_resume_margin" not in f.read_text()


def test_a_file_outside_koi_is_never_trusted(files, tmp_path):
    files({"mounts": [RW]})
    removed_checked.save({"demo"})
    other = tmp_path / "demo.yaml"
    other.write_text(paths.project_config("demo").read_text())
    assert loaded() == [RW] and config_mod.load(other, with_secrets=False).runner.mounts == [RO]


@pytest.mark.parametrize("value", [None, 5, {"runner": None}, {"runner": {"mounts": 5}}, {"runner": {"mounts": [1, {}]}}])
def test_odd_files_do_not_break_the_step(value):
    assert removed_settings.clean(value) == (value, [])
    assert mounts.machine_wide(value if isinstance(value, dict) else {}) == (value if isinstance(value, dict) else {})
