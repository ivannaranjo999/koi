"""`koi get roles`, `koi get|describe role` and `koi edit|set|delete role` (T-088): per project, no real editor, traversal rejected."""
import io
import subprocess

import pytest

from koi import cli, config as config_mod, paths, projects, prompts


@pytest.fixture
def proj(repo, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    pdir = projects.init_project(repo, "demo")
    monkeypatch.chdir(repo)
    return config_mod.load(pdir.name)


@pytest.fixture
def editor(monkeypatch):
    """A fake $EDITOR: appends a line to the file it is given and records the call."""
    calls = []

    def fake_call(cmd, *a, **kw):
        calls.append(cmd)
        with open(cmd[-1], "a") as f:
            f.write("EDITED\n")
        return 0

    monkeypatch.setenv("EDITOR", "fake-editor --flag")
    monkeypatch.delenv("VISUAL", raising=False)
    monkeypatch.setattr(subprocess, "call", fake_call)
    return calls


def run(*argv) -> int:
    return cli.main(["-p", "demo", "--no-input", argv[0], "role", *argv[1:]])


def koi(*argv) -> int:
    return cli.main(["-p", "demo", "--no-input", *argv])


def rdir():
    return paths.project_roles_dir("demo")


def test_roles_dir_is_built_by_paths_and_used_by_config(proj):
    assert proj.roles_dir == paths.project_dir("demo") / "roles"


def test_list_shows_built_in_override_and_custom(proj, capsys):
    rdir().mkdir(parents=True)
    (rdir() / "reviewer.md").write_text("mine\n")
    (rdir() / "docs.md").write_text("docs\n")
    assert koi("get", "roles") == 0
    lines = capsys.readouterr().out.splitlines()
    rows = {ln.split()[0]: ln.split()[1] for ln in lines[1:]}
    assert rows["reviewer"] == "override" and rows["docs"] == "custom"
    assert rows["builder"] == "built-in" and rows["architect"] == "built-in"
    assert lines[0].split() == ["ROLE", "SOURCE"]


def test_edit_copies_builtin_then_opens_editor(proj, editor, capsys):
    assert run("edit", "builder") == 0
    target = rdir() / "builder.md"
    assert target.read_text() == (prompts.PACKAGE_ROLES / "builder.md").read_text() + "EDITED\n"
    assert editor == [["fake-editor", "--flag", str(target)]]
    assert "copied the built-in" in capsys.readouterr().out


def test_edit_existing_override_does_not_recopy(proj, editor):
    rdir().mkdir(parents=True)
    (rdir() / "reviewer.md").write_text("mine\n")
    assert run("edit", "reviewer") == 0
    assert (rdir() / "reviewer.md").read_text() == "mine\nEDITED\n"


def test_edit_new_name_makes_a_custom_role(proj, editor, capsys):
    assert run("edit", "auditor") == 0
    assert (rdir() / "auditor.md").read_text() == "EDITED\n"
    assert "new custom role auditor" in capsys.readouterr().out
    assert prompts.role_kind("auditor", rdir()) == "custom"


def test_edit_warns_when_the_result_is_empty(proj, monkeypatch, capsys):
    monkeypatch.setenv("EDITOR", "true")
    monkeypatch.setattr(subprocess, "call", lambda cmd, *a, **kw: 0)
    assert run("edit", "empty-one") == 0
    assert "is empty" in capsys.readouterr().err


@pytest.mark.parametrize("bad", ["../evil", "a/b", "..", "_common", "x.y"])
def test_path_like_names_are_rejected_before_any_file_is_touched(proj, editor, bad, capsys):
    with pytest.raises(SystemExit) as e:
        run("edit", bad)
    assert e.value.code and "bad role name" in str(e.value)
    assert editor == []
    assert not any(p.name.startswith("evil") for p in rdir().parent.rglob("*.md"))


def test_reset_deletes_override_and_builtin_is_used_again(proj, capsys):
    rdir().mkdir(parents=True)
    (rdir() / "uiux.md").write_text("mine\n")
    assert run("set", "uiux", "--default") == 0
    assert not (rdir() / "uiux.md").exists()
    assert "built-in is used again" in capsys.readouterr().out
    assert run("set", "uiux", "--default") == 0  # nothing to reset
    assert "uses the built-in prompt" in capsys.readouterr().out


def test_a_custom_role_is_deleted_not_reset(proj, capsys):
    rdir().mkdir(parents=True)
    (rdir() / "mine.md").write_text("x\n")
    assert run("set", "mine", "--default") == 1
    assert "koi delete role mine" in capsys.readouterr().err
    assert run("delete", "mine") == 1
    assert (rdir() / "mine.md").exists()
    assert "add -y" in capsys.readouterr().err
    assert run("delete", "mine", "-y") == 0
    assert not (rdir() / "mine.md").exists()
    assert run("delete", "mine", "-y") == 1 and "no role 'mine'" in capsys.readouterr().err


def test_delete_asks_in_a_terminal(proj, monkeypatch, capsys):
    rdir().mkdir(parents=True)
    (rdir() / "mine.md").write_text("x\n")
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    answers = iter(["n", "y"])
    monkeypatch.setattr("builtins.input", lambda *_: next(answers))
    assert cli.main(["-p", "demo", "delete", "role", "mine"]) == 1 and (rdir() / "mine.md").exists()
    assert cli.main(["-p", "demo", "delete", "role", "mine"]) == 0 and not (rdir() / "mine.md").exists()


def test_delete_refuses_a_built_in_role_and_keeps_its_override(proj, capsys):
    rdir().mkdir(parents=True)
    (rdir() / "uiux.md").write_text("mine\n")
    assert run("delete", "uiux", "-y") == 1
    assert "koi set role uiux --default" in capsys.readouterr().err and (rdir() / "uiux.md").exists()


@pytest.mark.parametrize("argv", [[], ["--default", "--from", "x"], ["skills=a", "--default"], ["tools=a"], ["skills"]])
def test_set_takes_one_change(proj, capsys, argv):
    with pytest.raises(SystemExit) as e:
        run("set", "builder", *argv)
    assert e.value.code == 2


def test_reset_unknown_role_is_an_error(proj, capsys):
    assert run("set", "ghost", "--default") == 1
    assert "no role 'ghost'" in capsys.readouterr().err


def test_card_and_describe(proj, capsys):
    assert koi("get", "role", "reviewer") == 0
    card = capsys.readouterr().out
    rows = dict(ln.split(":", 1) for ln in card.splitlines())
    assert rows["Source"].strip() == "built-in" and rows["Used in"].strip() == "review"
    assert rows["Model"].strip() and rows["Skills"].strip() and "built-in is in use" in rows["Differs"]
    assert prompts.builtin_text("reviewer") not in card
    assert koi("describe", "role", "reviewer") == 0
    out = capsys.readouterr().out
    assert out.startswith(card) and prompts.builtin_text("reviewer").rstrip() in out


def test_card_says_whether_it_differs(proj, capsys):
    rdir().mkdir(parents=True)
    for text, words in ((prompts.builtin_text("reviewer"), "same as the built-in"), ("mine\n", "yes, from the built-in")):
        (rdir() / "reviewer.md").write_text(text)
        assert koi("get", "role", "reviewer") == 0
        out = capsys.readouterr().out
        assert "override (" in out and words in out
    (rdir() / "docs.md").write_text("docs\n")
    assert koi("get", "role", "docs") == 0
    out = capsys.readouterr().out
    assert "no built-in" in out and "no stage of this project's workflow" in out


def test_card_model_is_what_the_stage_and_role_say(proj, capsys):
    cfg = paths.config_dir() / "projects" / "demo.yaml"
    cfg.write_text(cfg.read_text() + "\nroles:\n  builder:\n    model: small\n")
    assert koi("get", "role", "builder") == 0
    assert "haiku (fixed by builder config)" in capsys.readouterr().out


@pytest.mark.parametrize("role", ["builder", "resolver", "architect", "diffreview", "uiux"])
def test_every_kind_of_role_has_a_card(proj, capsys, role):
    assert koi("get", "role", role) == 0
    assert "Model:" in capsys.readouterr().out


@pytest.mark.parametrize("override", [None, "# mine\n\nüber … text\n"])
def test_prompt_piped_into_set_changes_nothing(proj, monkeypatch, capsys, override):
    if override:
        rdir().mkdir(parents=True)
        (rdir() / "reviewer.md").write_text(override, encoding="utf-8")
    before = prompts.role_text("reviewer", rdir())
    assert koi("get", "role", "reviewer", "--prompt") == 0
    out, err = capsys.readouterr()
    assert out == before and err == ""
    monkeypatch.setattr("sys.stdin", io.StringIO(out))
    assert koi("set", "role", "reviewer", "--from", "-") == 0
    assert (rdir() / "reviewer.md").read_text(encoding="utf-8") == before


def test_prompt_needs_a_name_and_a_role(proj, capsys):
    with pytest.raises(SystemExit) as e:
        koi("get", "role", "--prompt")
    assert e.value.code == 2
    assert koi("get", "role", "ghost", "--prompt") == 1


def test_missing_name_is_a_usage_error(proj, capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["-p", "demo", "--no-input", "describe", "role"])
    assert e.value.code == 2
    assert "NAME" in capsys.readouterr().err


def test_override_is_used_by_system_prompt_of_a_run(proj):
    rdir().mkdir(parents=True)
    (rdir() / "reviewer.md").write_text("# my reviewer\n")
    assert prompts.system_prompt("reviewer", proj.roles_dir).endswith("# my reviewer\n")
