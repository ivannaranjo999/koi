import difflib
import stat

import pytest
import yaml

from koi import config as config_mod, config_secrets, envedit, filewrite, paths, yamledit as y
from koi.yamledit import UnsupportedYaml
from tests import old_template


def template(**kw) -> str:
    args = dict(name="demo", repo="/r", billing="subscription", runner="docker", release_branch="main",
                work_branch="dev", auto_merge="false", verify="null")
    args.update(kw)
    return old_template.TEMPLATE.format(**args)


def changed_lines(a: str, b: str) -> tuple[list[str], list[str]]:
    removed, added = [], []
    for line in difflib.ndiff(a.splitlines(), b.splitlines()):
        if line.startswith("- "):
            removed.append(line[2:])
        elif line.startswith("+ "):
            added.append(line[2:])
    return removed, added


def test_set_existing_keeps_comment_and_every_other_line():
    t = template()
    new = y.set_value(t, "billing.max_parallel", 4)
    removed, added = changed_lines(t, new)
    assert len(removed) == 1 and len(added) == 1
    assert removed[0].startswith("  max_parallel: 2 ")
    assert added[0].startswith("  max_parallel: 4 ")
    assert added[0].index("#") == removed[0].index("#")  # comment stays in its column
    assert yaml.safe_load(new)["billing"]["max_parallel"] == 4


def test_every_template_line_survives_a_set():
    t = template()
    new = y.set_value(t, "limits.run_timeout_min", 5)
    assert [ln for ln in t.splitlines() if "run_timeout_min" not in ln] == \
           [ln for ln in new.splitlines() if "run_timeout_min" not in ln]


def test_insert_missing_key_at_end_of_section():
    t = template()
    new = y.set_value(t, "runner.mount_copy_max_mb", 250)
    removed, added = changed_lines(t, new)
    assert removed == [] and added == ["  mount_copy_max_mb: 250"]
    lines = new.splitlines()
    assert lines[lines.index("  mount_copy_max_mb: 250") - 1].startswith("  memory:")
    assert config_mod.load(_tmp_yaml(new), with_secrets=False).runner.mount_copy_max_mb == 250


def test_insert_missing_section_appended():
    t = template()
    new = y.set_value(t, "roles.builder.model", "opus")
    assert new.startswith(t)
    assert new[len(t):] == "\nroles:\n  builder:\n    model: opus\n"
    cfg = config_mod.load(_tmp_yaml(new), with_secrets=False)
    assert cfg.roles["builder"].model == "opus" and cfg.billing.max_parallel == 2


def test_insert_nested_into_existing_section():
    t = template()
    new = y.set_value(t, "models.routing.planner.small", "large")
    assert "models:" in new and new.count("models:") == 1
    assert yaml.safe_load(new)["models"]["routing"] == {"planner": {"small": "large"}}


def test_reset_removes_only_that_key():
    t = template()
    new = y.delete_key(t, "limits.run_timeout_min")
    removed, added = changed_lines(t, new)
    assert added == [] and len(removed) == 1 and removed[0].startswith("  run_timeout_min:")
    assert y.delete_key(t, "git.no_such_key") == t
    assert y.delete_key(t, "nosection.key") == t


def test_reset_last_key_keeps_empty_section():
    text = "a: 1\nsec:\n  only: 2  # c\n# tail\n"
    new = y.delete_key(text, "sec.only")
    assert new == "a: 1\nsec:\n# tail\n"
    assert yaml.safe_load(new) == {"a": 1, "sec": None}
    assert y.set_value(new, "sec.only", 3) == "a: 1\nsec:\n  only: 3\n# tail\n"


def test_set_into_empty_file_and_comment_only_file():
    assert y.set_value("", "max_parallel", 3) == "max_parallel: 3\n"
    assert y.set_value("# hello\n", "max_parallel", 3) == "# hello\n\nmax_parallel: 3\n"
    assert y.set_value("a: 1", "b", 2) == "a: 1\n\nb: 2\n"


def test_strings_lists_and_quoting():
    t = template()
    new = y.set_value(t, "runner.cpus", "4")
    assert '  cpus: "4"' in new and yaml.safe_load(new)["runner"]["cpus"] == "4"
    new = y.set_value(t, "git.verify_command", "make test # all")
    assert yaml.safe_load(new)["git"]["verify_command"] == "make test # all"
    assert "# run on the merged code" in new
    new = y.set_value(t, "brain.append_only", ["A, b.md", "yes", "Log.md"])
    assert yaml.safe_load(new)["brain"]["append_only"] == ["A, b.md", "yes", "Log.md"]
    for odd in ["true", "null", "1.5", "a: b", "- x", "{x}", "'q'", "", " pad", "@x"]:
        assert yaml.safe_load(y.set_value("k: 1\n", "k", odd)) == {"k": odd}


def test_block_list_becomes_inline():
    text = "git:\n  ids:\n    - 1\n    - 2  # x\nother: 1  # keep\n"
    assert y.set_value(text, "git.ids", [3]) == "git:\n  ids: [3]\nother: 1  # keep\n"


def test_quoted_keys_and_unknown_keys_preserved():
    text = '"billing":\n  mode: api\n  custom_thing: 7   # mine\nzzz: [1]\n'
    new = y.set_value(text, "billing.mode", "subscription")
    assert new == '"billing":\n  mode: subscription\n  custom_thing: 7   # mine\nzzz: [1]\n'


def test_four_space_indent():
    text = "billing:\n    mode: api\n"
    assert y.set_value(text, "billing.max_parallel", 3) == "billing:\n    mode: api\n    max_parallel: 3\n"
    assert y.set_value(text, "roles.tester.max_turns", 9).endswith("roles:\n    tester:\n        max_turns: 9\n")


@pytest.mark.parametrize("text,path", [
    ("billing: {mode: api}\n", "billing.mode"),
    ("billing: {mode: api}\n", "billing.max_parallel"),
    ("a: &x 1\nb: *x\n", "b"),
    ("billing:\n  mode: |\n    api\n", "billing.mode"),
    ("git:\n  verify_command: make\n    test\n", "git.verify_command"),
    ("---\na: 1\n", "a"),
    ("base: &b\n  x: 1\nother:\n  <<: *b\n", "other.x"),
    ("sec: null\n", "sec.key"),
    ("a: 1\na: 2\n", "a"),
    ("{a: 1}\n", "a"),
    ("a: !!str 1\n", "a"),
])
def test_unsupported_shapes_raise_and_point_to_edit(text, path):
    with pytest.raises(UnsupportedYaml, match="koi edit config"):
        y.set_value(text, path, 5)


def test_not_a_mapping_or_invalid():
    with pytest.raises(UnsupportedYaml):
        y.set_value("- a\n- b\n", "a", 1)
    with pytest.raises(UnsupportedYaml):
        y.set_value("a: [1\n", "a", 1)


def test_format_scalar():
    assert y.format_scalar(1e-05) == "1.0e-05" and yaml.safe_load("k: 1.0e-05")["k"] == 1e-05
    assert y.format_scalar(None) == "null" and y.format_scalar(True) == "true"
    with pytest.raises(ValueError):
        y.format_scalar(float("nan"))


# ------------------------------------------------------------------ .env
def test_env_set_and_unset_keep_comments():
    from koi.projects import PROJECT_ENV, SHARED_ENV

    new = envedit.env_set(SHARED_ENV, "ANTHROPIC_API_KEY", "sk-123")
    assert new.replace("ANTHROPIC_API_KEY=sk-123", "ANTHROPIC_API_KEY=") == SHARED_ENV
    assert envedit.env_unset(new, "ANTHROPIC_API_KEY") == SHARED_ENV
    new = envedit.env_set(PROJECT_ENV, "GITHUB_TOKEN", "ghp_x")
    assert new == PROJECT_ENV + "GITHUB_TOKEN=ghp_x\n"
    assert config_secrets.parse_dotenv(new) == {"GITHUB_TOKEN": "ghp_x"}


def test_env_quoting_reads_back():
    for value in ["a b", "x#y", "a'b c", 'a"b c', "$HOME", "plain-1.2/x=y"]:
        new = envedit.env_set("", "K", value)
        assert config_secrets.parse_dotenv(new) == {"K": value}
    assert envedit.env_set("export K=1\nK=2\n", "K", "3") == "export K=3\n"
    for bad in ["two\nlines", " pad", "'quoted'"]:
        with pytest.raises(ValueError):
            envedit.env_set("", "K", bad)


# ------------------------------------------------------------------ files
def test_atomic_write_modes(tmp_path):
    p = tmp_path / "x.env"
    filewrite.atomic_write(p, "A=1\n", mode=0o600)
    assert p.read_text() == "A=1\n" and stat.S_IMODE(p.stat().st_mode) == 0o600
    q = tmp_path / "c.yaml"
    q.write_text("a: 1\n")
    q.chmod(0o640)
    filewrite.atomic_write(q, "a: 2\n")
    assert stat.S_IMODE(q.stat().st_mode) == 0o640
    assert sorted(f.name for f in tmp_path.iterdir()) == ["c.yaml", "x.env"]  # no temp files left


def test_backup_names_modes_and_pruning(tmp_path, monkeypatch):
    monkeypatch.setenv("KOI_HOME", str(tmp_path / "home"))
    env = paths.ensure_secret_file(paths.project_env("demo"), "K=v\n")
    yml = paths.global_config()
    yml.write_text("a: 1\n")
    b = filewrite.backup(env)
    assert b.name.endswith("-projects__demo.env") and stat.S_IMODE(b.stat().st_mode) == 0o600
    assert b.read_text() == "K=v\n"
    for _ in range(25):
        filewrite.backup(yml)
    names = [p.name for p in paths.config_backups_dir().iterdir()]
    assert sum(n.endswith("-koi.yaml") for n in names) == 20
    assert sum(n.endswith("-projects__demo.env") for n in names) == 1
    assert filewrite.backup(tmp_path / "missing.yaml") is None


def _tmp_yaml(text: str):
    import tempfile
    from pathlib import Path

    d = Path(tempfile.mkdtemp())
    p = d / "demo.yaml"
    p.write_text(text)
    return p


# ------------------------------------------------------------------ deleting from a mapping on one line
@pytest.mark.parametrize("text,path,new", [
    ("roles:\n  builder: { model: opus, max_parallel: 1 }   # mine\n", "roles.builder.max_parallel",
     "roles:\n  builder: { model: opus }                    # mine\n"),
    ("git:   {remote: up, push: true}\r\nx: 1\r\n", "git.remote", "git:   {push: true}\r\nx: 1\r\n"),
    ("d: {limits: {a: 1}, b: [1, 2], 'c': \"x, }#\"}\n", "d.b", "d: {limits: {a: 1}, 'c': \"x, }#\"}\n"),
    ("d: {limits: {a: 1, z: 2}, b: 1}\n", "d.limits.a", "d: {limits: {z: 2}, b: 1}\n"),
    ("g: {a: 'it''s, x', b: 2,}\n", "g.b", "g: {a: 'it''s, x',}\n"),
    ("g: {a: 1}  # only\n", "g.a", "g:         # only\n"),
    ("g: {a: 1}\n", "g.a", "g:\n"),
    ("g: {a: 1}\n", "g.missing", "g: {a: 1}\n"),
])
def test_delete_from_a_one_line_mapping(text, path, new):
    assert y.delete_key(text, path) == new


@pytest.mark.parametrize("text,path", [
    ("g: {a: 1,\n  b: 2}\n", "g.b"),  # goes on in the next line
    ("g: {a: &x 1, b: *x}\n", "g.a"),
    ("g: &k {a: 1}\n", "g.a"),
    ("g: {a: 1, ? b : 2}\n", "g.a"),
    ("{a: 1}\n", "a"),
])
def test_delete_refuses_other_flow_mappings(text, path):
    with pytest.raises(UnsupportedYaml, match="koi edit config"):
        y.delete_key(text, path)
