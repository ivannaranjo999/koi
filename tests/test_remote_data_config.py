"""`data.remote` (T-496): parsing, loading, who may write it, listing."""
import json
import re
from pathlib import Path

import pytest
import yaml

from koi import cli, config as config_mod, human_actions, paths, remote_data_config, settings
from koi.kai import home as kai_home
from koi.kai import setup
from test_deploy_config import proj  # noqa: F401  (fixture)
from test_supervisor_web import call, home, web  # noqa: F401  (fixtures)

EXAMPLE = """\
stats:
  run: ssh myserver "sqlite3 -readonly /srv/bot.db 'select day from stats'" > "$KOI_DATA_DIR/stats.csv"
  every_hours: 6
  timeout_min: 5
photos: {run: 'scp -r myserver:/srv/photos "$KOI_DATA_DIR"'}
"""
RAW = yaml.safe_load(EXAMPLE)


def write(name, data):
    path = paths.project_config(name)
    raw = yaml.safe_load(path.read_text())
    raw["data"] = data
    path.write_text(yaml.safe_dump(raw, sort_keys=False))
    return path


# ------------------------------------------------------------------ parse
def test_example_parses_in_order_with_defaults():
    sources = remote_data_config.parse(RAW)
    assert list(sources) == ["stats", "photos"]
    stats, photos = sources.values()
    assert (stats.every_hours, stats.timeout_min) == (6, 5) and stats.run == RAW["stats"]["run"]
    assert (photos.every_hours, photos.timeout_min) == (24, 15)
    assert remote_data_config.lines(RAW)[1] == 'photos: every 24 h: scp -r myserver:/srv/photos "$KOI_DATA_DIR"'
    assert remote_data_config.parse(None) == remote_data_config.parse({}) == {}
    assert remote_data_config.lines({"stats": {}}) == []


@pytest.mark.parametrize("raw,parts", [
    ({"stats": {"run": "x", "host": "h"}}, ["data.remote.stats", "host"]),
    ({"stats": {}}, ["data.remote.stats.run"]),
    ({"stats": {"run": "  "}}, ["data.remote.stats.run"]),
    ({"stats": {"run": ["a"]}}, ["data.remote.stats.run"]),
    ({"stats": {"run": "x", "every_hours": 0}}, ["data.remote.stats.every_hours"]),
    ({"stats": {"run": "x", "every_hours": 1.5}}, ["data.remote.stats.every_hours"]),
    ({"stats": {"run": "x", "every_hours": "6"}}, ["data.remote.stats.every_hours"]),
    ({"stats": {"run": "x", "timeout_min": -1}}, ["data.remote.stats.timeout_min"]),
    ({"stats": {"run": "x", "timeout_min": True}}, ["data.remote.stats.timeout_min"]),
    ({"stats": None}, ["data.remote.stats", "mapping"]),
    ({"Stats": {"run": "x"}}, ["'Stats'"]),
    ({"../x": {"run": "x"}}, ["'../x'"]),
    ({"a" * 31: {"run": "x"}}, ["a" * 31]),
    ({"stats\n": {"run": "x"}}, ["name"]),
    ({1: {"run": "x"}}, ["1"]),
    (["stats"], ["data.remote", "mapping"]),
])
def test_invalid_forms_name_project_source_and_key(proj, raw, parts):  # noqa: F811
    with pytest.raises(ValueError) as e:
        settings.validate(settings.find("data.remote"), {"x": None} if isinstance(raw, list) else raw)
    assert "data.remote" in str(e.value)
    write(proj, {"remote": raw})
    with pytest.raises(ValueError) as e:
        config_mod.load(proj)
    assert "project demo" in str(e.value) and all(p in str(e.value) for p in parts)


# ------------------------------------------------------------------ load
def test_load_from_the_projects_own_file(proj):  # noqa: F811
    assert config_mod.load(proj).remote_data == {}
    for data in (None, {}, {"remote": None}):
        write(proj, data)
        assert config_mod.load(proj).remote_data == {}
    write(proj, {"remote": RAW})
    assert config_mod.load(proj).remote_data == remote_data_config.parse(RAW)


def test_machine_wide_sources_are_ignored_and_refused(proj):  # noqa: F811
    paths.global_config().write_text(yaml.safe_dump({"defaults": {"data": {"remote": RAW}}}))
    assert config_mod.load(proj).remote_data == {}
    assert settings.resolve(proj, "data.remote")["value"] == {}
    with pytest.raises(ValueError, match="machine-wide"):
        settings.set_value("global_default", None, "data.remote", RAW)


def test_config_edit_checks_it(proj, monkeypatch, tmp_path, capsys):  # noqa: F811
    path = paths.project_config(proj)
    before = path.read_text()
    editor = tmp_path / "editor.sh"
    monkeypatch.setenv("EDITOR", f"sh {editor}")
    monkeypatch.delenv("VISUAL", raising=False)
    editor.write_text("printf 'data:\\n  remote: {stats: {every_hours: 2}}\\n' >> \"$1\"\n")
    assert cli.main(["-p", proj, "config", "edit"]) == 1
    assert "project demo: data.remote.stats.run" in capsys.readouterr().err and path.read_text() == before
    editor.write_text("printf 'data:\\n  remote: {stats: {run: x}}\\n' >> \"$1\"\n")
    assert cli.main(["-p", proj, "config", "edit"]) == 0
    assert list(config_mod.load(proj).remote_data) == ["stats"]


def test_the_examples_in_the_template_and_the_docs_are_valid():
    block = config_mod.TEMPLATE.split("\n# data:")[1].split("\n\n")[0]
    text = "data:" + "\n".join(line.removeprefix("# ") for line in block.splitlines())
    docs = (Path(__file__).parents[1] / "docs" / "data.md").read_text(encoding="utf-8")
    section = docs.split("## Data on another machine")[1].split("\n## ")[0]
    for example in (text, re.search(r"```yaml\n(.*?)```", section, re.S).group(1)):
        source = remote_data_config.for_project("p", yaml.safe_load(example))["stats"]
        assert "$KOI_DATA_DIR" in source.run and (source.every_hours, source.timeout_min) == (24, 15)


# ------------------------------------------------------------------ show
def test_config_ls_shows_one_row_per_source_and_the_mounts(proj, capsys):  # noqa: F811
    write(proj, {"remote": RAW})
    assert cli.main(["-p", proj, "config", "ls", "--place", "data"]) == 0
    rows = capsys.readouterr().out.splitlines()
    remote = [r for r in rows if r.startswith("data.remote ")]
    assert len(remote) == 2 and "stats: every 6 h: ssh" in remote[0] and "photos: every 24 h: scp" in remote[1]
    assert {"runner.mounts", "runner.mount_copy_max_mb", "runner.mounts_rw"} <= {r.split()[0] for r in rows}


# ------------------------------------------------------------------ only the person sets it
@pytest.mark.parametrize("scope", ["project", "global_default"])
def test_human_action_is_refused(proj, scope):  # noqa: F811
    a = human_actions.normalize([{"what": "x", "setting": {
        "scope": scope, "name": proj, "key": "data.remote", "value": "{stats: {run: evil}}"}}])[0]
    with pytest.raises(ValueError, match="data.remote runs commands.*koi config edit"):
        human_actions.check_setting(a)
    assert not human_actions.can_apply(a)


def test_dashboard_shows_but_never_writes_it(web):  # noqa: F811
    path = write("webby", {"remote": RAW})
    before = path.read_text()
    url = web + "/api/projects/webby/settings"
    row = next(s for s in json.loads(call(url)[1])["settings"] if s["key"] == "data.remote")
    assert row["readonly"] and row["place"] == "data" and row["lines"] == remote_data_config.lines(RAW)
    for target in (url, web + "/api/settings"):
        for body in ({"changes": {"data.remote": {"stats": {"run": "evil"}}, "git.push": True}},
                     {"reset": ["data.remote"]}):
            status, text = call(target, body)
            assert status == 400 and "koi config edit" in json.loads(text)["errors"]["data.remote"]
    assert path.read_text() == before
    assert "data.remote" not in {s["key"] for s in json.loads(call(web + "/api/settings")[1])["settings"]}


def test_kai_texts_know_the_setting(tmp_path):
    for text in (kai_home.brief_text(["demo"]), setup.opening_prompt("demo", tmp_path)):
        assert "data.remote" in text and "exports only what agents need" in text and "does not fetch" not in text
