"""`jobs.enabled` is now `jobs.disabled` with every job in it: the same jobs run as before (T-628)."""

import itertools
import json

import pytest
import yaml

from koi import config as config_mod, jobs, paths, removed_jobs, removed_settings

ALL = list(jobs.REGISTRY)
NO_KEY = object()
SECTIONS = [None, *({k: v for k, v in (("enabled", on), ("disabled", names)) if v is not NO_KEY}
                    for on, names in itertools.product((NO_KEY, True, False, None), (NO_KEY, [], ["backup"], ["own", *ALL])))]


def dump(data):
    return yaml.safe_dump(data, default_flow_style=None)  # lists on one line, as koi writes them


@pytest.fixture
def files(tmp_path):
    """Write koi.yaml and the project file with these `jobs` sections (None: no section)."""
    paths.projects_config_dir().mkdir(parents=True)

    def write(own, above, text=None):
        paths.project_config("alpha").write_text(text or dump(
            {"project": {"repo": str(tmp_path)}, **({} if own is None else {"jobs": own})}))
        paths.global_config().write_text(dump(
            {"dashboard": False, **({} if above is None else {"defaults": {"jobs": above}})}))
    return write


def runs():
    off = config_mod.load("alpha").jobs.disabled or []
    return {name for name in ALL if name not in off}


def ran_before(own, above):
    """What ran while koi still had the key: each of the two keys was the project's own, else the machine-wide one."""
    above = above or {}
    if own and own.get("enabled") and "disabled" not in own and above.get("enabled", True) and set(ALL) <= set(above.get("disabled", [])):
        return set(ALL)  # the one exception: it looks like a koi.yaml whose `enabled: false` is moved already
    section = {"enabled": True, "disabled": [], **above, **(own or {})}
    return {name for name in ALL if section["enabled"] and name not in section["disabled"]}


def text():
    return [p.read_text() for p in (paths.project_config("alpha"), paths.global_config())]


@pytest.mark.parametrize("above", SECTIONS, ids=str)
def test_the_same_jobs_run_before_and_after_the_files_are_cleaned(files, capsys, above):
    for own in SECTIONS:
        files(own, above)
        assert runs() == ran_before(own, above), own  # only read
        removed_settings.clean_files()
        assert "by hand" not in capsys.readouterr().err
        assert runs() == ran_before(own, above), own
        assert not any("enabled" in t for t in text())
        before = text()
        removed_settings.clean_files()
        assert text() == before and capsys.readouterr().err == ""


def test_what_is_said(files, capsys):
    files({"enabled": True}, {"enabled": False, "disabled": ["backup"]})
    removed_settings.clean_files()
    machine, alpha = capsys.readouterr().err.splitlines()
    assert "defaults.jobs.enabled was false, now defaults.jobs.disabled names every job koi has" in machine
    assert "jobs.enabled was true, now jobs.disabled is [\"backup\"]: the jobs stay on here" in alpha
    files({"disabled": ["backup"]}, {"enabled": False})
    removed_settings.clean_files()
    assert "jobs.enabled was false in koi.yaml, now jobs.disabled names every job" in capsys.readouterr().err
    files({"enabled": True}, {"enabled": True})
    removed_settings.clean_files()
    assert "was" not in capsys.readouterr().err  # the old default loses nothing


@pytest.mark.parametrize("section", ["jobs: {enabled: false}   # quiet\n", "jobs:\n  enabled: false\n",
                                     "jobs: {enabled: false, disabled: [backup]}\n"])
def test_every_layout_of_the_section_is_edited(files, tmp_path, capsys, section):
    files(None, None, f"project: {{repo: {tmp_path}}}\n{section}git: {{push: false}}\n")
    removed_settings.clean_files()
    assert "by hand" not in capsys.readouterr().err
    data = yaml.safe_load(paths.project_config("alpha").read_text())
    assert set(data["jobs"]) == {"disabled"} and sorted(data["jobs"]["disabled"]) == sorted(ALL)
    assert data["git"] == {"push": False}


@pytest.mark.parametrize("own", [{"enabled": True}, {"disabled": ["backup"]}])
def test_the_project_waits_when_koi_yaml_cannot_be_edited(files, capsys, own):
    files(own, None)
    paths.global_config().write_text("defaults:\n  jobs: &quiet\n    enabled: false\n")
    before, ran = text(), ran_before(own, {"enabled": False})
    removed_settings.clean_files()
    assert text() == before and capsys.readouterr().err.count("by hand") == 2 and runs() == ran


def test_a_project_that_could_not_be_written_keeps_its_jobs(files, capsys, monkeypatch):
    """koi.yaml is cleaned already and holds every job; the project's `enabled: true` still counts more."""
    files({"enabled": True}, {"enabled": False})
    write = removed_settings._write
    monkeypatch.setattr(removed_settings, "_write", lambda path, new: write(path, new)
                        if path == paths.global_config() else (_ for _ in ()).throw(OSError("read-only")))
    removed_settings.clean_files()
    assert "enabled: true" in text()[0] and json.dumps("enabled") not in text()[1] and runs() == set(ALL)
    monkeypatch.undo()
    monkeypatch.setenv("KOI_HOME", str(paths.home()))


def test_damaged_sections_are_left_for_the_loader():
    for own in (None, [], "x", 5):
        assert removed_jobs.move(own, {"enabled": False}) is None
