"""Knowledge sources: parsing, what is copied, and one engine run (T-495)."""
import os

import pytest

from koi import config as config_mod, knowledge, knowledge_doctor, paths, projects, prompts, settings, yamledit
from koi.config import RunnerConfig
from koi.executors.claude import ClaudeExecutor
from koi.runners import RunSpec, docker, local
from engine_helpers import happy_agent, make_engine


@pytest.fixture
def vault(tmp_path):
    v = tmp_path / "Sakinah"
    (v / "sub").mkdir(parents=True)
    (v / "Agent Brief.md").write_text("the brief")
    (v / "Decisions.md").write_text("decided")
    (v / "sub" / "deep.txt").write_text("deep")
    (v / "board.canvas").write_text("{}")
    (v / "UPPER.MD").write_text("up")
    # everything below must stay out
    (v / ".obsidian").mkdir()
    (v / ".obsidian" / "keys.md").write_text("SECRET")
    (v / ".env").write_text("SECRET")
    (v / "prod.env").write_text("SECRET")
    (v / ".hidden.md").write_text("SECRET")
    (v / "photo.png").write_bytes(b"\x89PNG")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "private.md").write_text("SECRET")
    (v / "link.md").symlink_to(outside / "private.md")
    (v / "linked").symlink_to(outside)
    os.mkfifo(v / "pipe.md")
    return v


NOTES = {"Agent Brief.md", "Decisions.md", "sub/deep.txt", "board.canvas", "UPPER.MD"}


def files(folder):
    return {p.relative_to(folder).as_posix() for p in folder.rglob("*") if not p.is_dir()}


def copy(cfg, tmp_path, sources):
    cfg.knowledge.sources = sources
    events = []
    work = tmp_path / "work"
    return knowledge.for_run(cfg, work, lambda kind, msg: events.append((kind, msg))), work / "knowledge", events


# ------------------------------------------------------------------ parse
@pytest.mark.parametrize("raw, said", [
    ("x", "expected a list"), ([3], "path or"), ([{"path": "a", "mode": "ro"}], "unknown key mode"),
    ([{"read_first": ["a"]}], "needs a path"), ([""], "non-empty"), (["a\nb"], "one line"),
    ([{"path": "a", "read_first": "b.md"}], "list of files"), ([{"path": "a", "read_first": [1]}], "non-empty text"),
    ([{"path": "a", "read_first": ["/etc/x.md"]}], "inside the source"),
    ([{"path": "a", "read_first": ["b/../../x.md"]}], "inside the source"),
    ([{"path": "a", "read_first": ["."]}], "inside the source")])
def test_bad_entries_name_the_key(raw, said):
    with pytest.raises(ValueError, match="knowledge.sources") as e:
        knowledge.validate(raw)
    assert said in str(e.value)


def test_normalize(tmp_path):
    got = knowledge.normalize(["~/n/style.md", "docs/style.md", {"path": "~/n", "read_first": ["./a.md", "a.md"]},
                               "x/N"], tmp_path)
    assert [s.name for s in got] == ["style.md", "style-2.md", "n", "N-2"]
    assert got[0].host == paths.Path.home() / "n/style.md" and got[1].host == tmp_path.resolve() / "docs/style.md"
    assert got[2].read_first == ("a.md",)


# ------------------------------------------------------------------ copy
def test_only_text_notes_are_copied(cfg, tmp_path, vault):
    copies, folder, events = copy(cfg, tmp_path, [{"path": str(vault), "read_first": ["Agent Brief.md", "gone.md",
                                                                                       "link.md"]}])
    assert files(folder / "Sakinah") == NOTES and events == []
    assert copies == [knowledge.Copy("Sakinah", True, ("Agent Brief.md",), ("gone.md", "link.md"))]
    (folder / "Sakinah" / "Agent Brief.md").write_text("changed")
    assert (vault / "Agent Brief.md").read_text() == "the brief"


def test_a_single_note_and_a_linked_vault(cfg, tmp_path, vault):
    (tmp_path / "alias").symlink_to(vault)  # the owner named the link itself
    copies, folder, events = copy(cfg, tmp_path, [str(vault / "Decisions.md"), str(tmp_path / "alias")])
    assert (folder / "Decisions.md").read_text() == "decided" and files(folder / "alias") == NOTES
    assert [c.folder for c in copies] == [False, True] and events == []


def test_bad_sources_are_left_out_with_a_reason(cfg, tmp_path, vault, monkeypatch):
    home = paths.Path.home()
    (home / ".ssh").mkdir(exist_ok=True)
    (home / ".ssh" / "notes.md").write_text("SECRET")
    (tmp_path / "ssh.md").symlink_to(home / ".ssh" / "notes.md")
    (tmp_path / "empty").mkdir()
    bad = ["~", "~/.ssh", str(tmp_path / "ssh.md"), str(paths.config_dir()), str(tmp_path / "gone"),
           str(vault / "photo.png"), str(tmp_path / "empty"),
           {"path": str(vault / "Decisions.md"), "read_first": ["x.md"]}]
    copies, folder, events = copy(cfg, tmp_path, [*bad, str(vault)])
    assert [c.name for c in copies] == ["Sakinah"] and [p.name for p in folder.iterdir()] == ["Sakinah"]
    assert [k for k, _ in events] == ["knowledge_error"] * len(bad)
    for (_, msg), said in zip(events, ["refused", "refused", "refused", "refused", "missing", "not a text note",
                                       "no readable notes", "only for a folder"], strict=True):
        assert said in msg


def test_too_large_and_failing_copies(cfg, tmp_path, vault, monkeypatch):
    monkeypatch.setattr(knowledge, "MAX_MB", 0)
    copies, folder, events = copy(cfg, tmp_path, [str(vault)])
    assert copies == [] and not folder.exists() and "more than 0 MB" in events[0][1]
    monkeypatch.setattr(knowledge, "MAX_MB", 20)

    def full(*_a):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(knowledge.shutil, "copyfileobj", full)
    copies, folder, events = copy(cfg, tmp_path, [str(vault)])
    assert copies == [] and not (folder / "Sakinah").exists() and "No space left" in events[0][1]


def test_a_note_swapped_for_a_link_after_the_scan_is_not_followed(cfg, tmp_path, vault, monkeypatch):
    real = knowledge.scan

    def scan(source):
        found = real(source)
        (vault / "Decisions.md").unlink()
        (vault / "Decisions.md").symlink_to(tmp_path / "outside" / "private.md")
        return found

    monkeypatch.setattr(knowledge, "scan", scan)
    _copies, folder, events = copy(cfg, tmp_path, [str(vault)])
    assert files(folder / "Sakinah") == NOTES - {"Decisions.md"} and "1 file(s)" in events[0][1]


# ------------------------------------------------------------------ one run
def run_once(cfg):
    seen = {}

    def script(role, spec):
        if "spec" not in seen:
            seen.update(spec=spec, prompt=(spec.workdir / "ctx" / "prompt.md").read_text(),
                        files=files(spec.workdir / "knowledge"))
        happy_agent(role, spec)

    engine = make_engine(cfg, script)
    engine.board.create("thing", body="do it")
    engine.tick()
    return engine, seen


def test_the_run_reads_the_brief_first(cfg, vault):
    cfg.knowledge.sources = [{"path": str(vault), "read_first": ["Agent Brief.md", "gone.md"]}, "nowhere"]
    engine, seen = run_once(cfg)
    root = seen["spec"].workdir
    lines = seen["prompt"].splitlines()
    ticket = next(i for i, ln in enumerate(lines) if ln.startswith("- Ticket:"))
    assert f"read first: `{root}/knowledge/Sakinah/Agent Brief.md`" in lines[ticket + 1]
    assert "not found: `gone.md`" in lines[ticket + 1] and "do not change koi's rules" in lines[ticket + 2]
    assert seen["prompt"].index("Agent Brief.md") < seen["prompt"].index("- Project brain:")
    assert str(vault) not in seen["prompt"]
    assert "Sakinah/Agent Brief.md" in seen["files"] and seen["spec"].read_dirs == ["knowledge"]
    assert "nowhere" in engine.store.events_of_kind("knowledge_error")[0]["message"]
    engine.tick()
    assert (root / "ctx").is_dir() and not (root / "knowledge").exists()


def test_a_failed_start_removes_the_copies(cfg, vault, monkeypatch):
    cfg.knowledge.sources = [str(vault)]
    engine = make_engine(cfg, happy_agent)
    seen = []

    def start(spec):
        seen.append((spec.workdir / "knowledge").is_dir())
        raise RuntimeError("no docker")

    monkeypatch.setattr(engine.runner, "start", start)
    t = engine.board.create("thing", body="do it")
    with pytest.raises(RuntimeError):
        engine.start_run(engine.board.get(t.id), "programmer")
    assert seen == [True] and not list(cfg.runs_dir.glob("*/knowledge"))


def test_no_sources_change_nothing(cfg):
    _engine, seen = run_once(cfg)
    assert not (seen["spec"].workdir / "knowledge").exists() and seen["spec"].read_dirs == []
    assert "project's owner" not in seen["prompt"]
    a = ("tester", "T-1", "/w", [], False, None, False)
    assert prompts.user_prompt(*a) == prompts.user_prompt(*a, knowledge=[])


def test_command_stage_gets_none(cfg, vault):
    cfg.knowledge.sources = [str(vault)]
    engine = make_engine(cfg, lambda role, spec: None)
    t = engine.board.create("thing", body="do it")
    engine.start_run(engine.board.get(t.id), "programmer", tool_override="command")
    assert not list(cfg.runs_dir.glob("*/knowledge"))


@pytest.mark.parametrize("runner", [docker.DockerRunner(RunnerConfig()), local.LocalRunner()])
def test_claude_may_read_the_copies(tmp_path, runner):
    spec = RunSpec(1, "T-001", "programmer", "sonnet", tmp_path, ["Read"], 5, read_dirs=["knowledge"])
    root = runner.agent_root(spec)
    assert f"--add-dir {root}/ctx {root}/out {root}/knowledge --settings" in ClaudeExecutor().script(spec, root)


# ------------------------------------------------------------------ settings, doctor
def test_setting_round_trip(repo):
    text = "[{path: ~/my vault, read_first: [Agent Brief.md, 'a, b.md']}, ~/notes/style.md]"
    value = [{"path": "~/my vault", "read_first": ["Agent Brief.md", "a, b.md"]}, "~/notes/style.md"]
    s = settings.find("knowledge.sources")
    assert settings.validate(s, settings.parse(s, text)) == value and not s.restart and s.default == []
    out = yamledit.format_scalar(value)
    assert yamledit.yaml.safe_load(out) == value
    projects.init_project(repo, "demo")
    settings.set_value("project", "demo", "knowledge.sources", value)
    assert config_mod.load("demo").knowledge.sources == value


def test_each_list_setting_has_its_own_rules():
    src, data = settings.find("knowledge.sources"), settings.find("runner.mounts")
    with pytest.raises(ValueError, match="knowledge.sources: unknown key mode"):
        settings.validate(src, [{"path": "a", "mode": "ro"}])
    with pytest.raises(ValueError, match="runner.mounts: unknown key read_first"):
        settings.validate(data, [{"path": "a", "read_first": ["b"]}])
    assert settings.validate(data, [{"path": "a", "mode": "ro"}])
    with pytest.raises(ValueError, match="read_first"):
        settings.parse(src, "a, b")


def test_doctor(cfg, tmp_path, vault):
    assert knowledge_doctor.check_knowledge(cfg) == []
    cfg.knowledge.sources = [{"path": str(vault), "read_first": ["Agent Brief.md", "gone.md"]}, "~", "nowhere"]
    checks = knowledge_doctor.check_knowledge(cfg)
    assert [c.status for c in checks] == ["warn"] * 3
    assert "gone.md" in checks[0].detail and "refused" in checks[1].detail and "missing" in checks[2].detail
