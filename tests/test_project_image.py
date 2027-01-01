"""The agent image of one project (T-641). Docker is faked: nothing is built and nothing is downloaded."""
from __future__ import annotations

import datetime as dt
import json
import re
from types import SimpleNamespace

import pytest

from conftest import make_repo
from koi import (agent_images, cli, config, image_need, image_refresh, jobs, lifecycle, needs, paths, project_image, small_changes,
                 tool_update, toolchain_image, toolchain_recipes, toolchains)
from koi.runners import docker as docker_runner

SHARED, OWN = "koi-agent:latest", "koi-agent-old:latest"
POM = "<project><properties><maven.compiler.source>1.6</maven.compiler.source></properties></project>"
MIX = {"pom.xml": POM, ".travis.yml": "language: python\npython: ['2.7']\n", "composer.json": '{"require": {"php": "5.6.*"}}'}


class Docker:
    """Images as {tag: {id, labels, claude, has}}. A build from the shared Dockerfile has no language versions; one from a
    project's file has those its label names, and the labels of its base."""

    def __init__(self, build=0, breaks="", code=None):
        self.calls, self.build, self.breaks, self.n, self.no_tag = [], build, breaks, 0, False
        self.images = {}
        self.shared(SHARED, "2.1.355", code or docker_runner.agent_image_hash())

    def add(self, name, **image):
        self.n += 1
        self.images[name] = {"id": f"id{self.n}", **image}

    def shared(self, name, claude, code):
        self.add(name, labels={"koi.code": code, "koi.browser": "1", "koi.tools": "claude"}, claude=claude, has=[])

    def find(self, ref):
        return self.images.get(ref) or next((i for i in self.images.values() if i["id"] == ref), None)

    def builds(self):
        return [c for c in self.calls if c[1] == "build"]

    def has(self, name):
        return [r.key for r in self.images[name]["has"]]

    def call(self, cmd):
        """`subprocess.call` of `docker.build_image`."""
        return self(cmd).returncode

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        out = lambda code=0, text="", err="": SimpleNamespace(returncode=code, stdout=text, stderr=err)
        if cmd[1:3] == ["image", "inspect"]:
            img, fmt = self.find(cmd[5]), cmd[4]
            if img is None:
                return out(1)
            if "RepoTags" in fmt:
                return out(0, f"{img['id']}|{sum(i is img for i in self.images.values())}")
            if "|" in fmt:
                return out(0, f"{img['labels']['koi.code']}|{img['labels']['koi.browser']}|{img['id']}")
            return out(0, img["labels"].get(fmt.split('"')[1], "") if "Labels" in fmt else img["id"])
        if cmd[1] == "build":
            new, labels = cmd[cmd.index("-t") + 1], dict(a.split("=", 1) for f, a in zip(cmd, cmd[1:]) if f == "--label")
            if cmd[-1] == str(docker_runner.image_dir()):
                claude = next((a.split("=")[1] for a in cmd if a.startswith("CLAUDE_CODE_VERSION=")), "2.1.355")
                self.shared(new, claude, labels["koi.code"])
                return out()
            if self.build:
                return out(self.build, err="E: boom")
            text = open(cmd[-1] + "/Dockerfile").read()
            base = self.images[re.findall(r"^FROM (\S+)", text, re.M)[-1]]
            self.add(new, labels={**base["labels"], **labels}, claude=base["claude"], has=project_image.recipes_in(text))
        elif cmd[1] == "tag":
            if self.no_tag:
                return out(1, err="no space left")
            self.images[cmd[3]] = self.images[cmd[2]]
        elif cmd[1] == "rmi":
            self.images.pop(cmd[2], None)
        elif cmd[1] == "run":
            entry = cmd[cmd.index("--entrypoint") + 1]
            img = self.find(cmd[cmd.index("--entrypoint") + 2])
            if entry == "claude":
                return out(0, f"{img['claude']} (Claude Code)")
            if entry == "sh":
                lines = [f"{r.language}\t{'version ' if r.language == 'java' else ''}{r.says}" for r in img["has"]]
                return out(0, "\n".join([*lines, "node\tv22.1.0"]))
            said = {tuple(c): says for c, says in toolchain_recipes.checks(img["has"])}
            asked = (entry, *cmd[cmd.index("--entrypoint") + 3:])
            return out(0, err=said[asked]) if asked in said and entry != self.breaks else out(127, err="not found")
        return out()


@pytest.fixture
def docker(monkeypatch):
    return use(monkeypatch, Docker())


def use(monkeypatch, fake):
    import subprocess

    toolchain_image._CACHE.clear()
    agent_images._IMAGE_CACHE.clear()
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: fake(cmd, **kw) if cmd[0] == "docker" else REAL(cmd, **kw))
    for name in ("image_label", "docker_ok"):  # their default `run` was bound at import
        real = getattr(agent_images, name)
        monkeypatch.setattr(agent_images, name, lambda *a, _real=real, **kw: _real(*with_run(a, kw, fake, _real), **kw))
    for module, name in ((project_image, "plan"), (project_image, "build"), (project_image, "rebuild"),
                         (project_image, "rebuild_all"), (project_image, "current"),
                         (project_image, "owner"), (project_image, "base_of"),
                         (toolchain_image, "installed"), (agent_images, "kept_versions"), (tool_update, "shared_image")):
        real = getattr(module, name)
        monkeypatch.setattr(module, name, lambda *a, _real=real, **kw: _real(*with_run(a, kw, fake, _real), **kw))
    monkeypatch.setattr(docker_runner.subprocess, "call", fake.call)
    return fake


def with_run(args, kw, fake, real):
    """Gives `fake` as `run` when the caller named none."""
    import inspect

    at = list(inspect.signature(real).parameters).index("run")
    if len(args) > at:
        return tuple(fake if i == at and a is None else a for i, a in enumerate(args))
    kw["run"] = kw.get("run") or fake
    return args


import subprocess as _subprocess  # noqa: E402

REAL = _subprocess.run


def make(tmp_path, name="old", files=MIX, extra=""):
    folder = tmp_path / name
    folder.mkdir()
    repo = make_repo(folder)
    for file, text in files.items():
        (repo / file).write_text(text)
    path = paths.project_config(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"project: {{name: {name}, repo: {repo}}}\n{extra}")
    paths.project_dir(name).mkdir(parents=True, exist_ok=True)
    return config.load(name)


def koi(*argv, project="old"):
    return cli.main(["-p", project, *argv])


def image_of(name="old"):
    return config.load(name).runner.image


def built(tmp_path, docker, **kw):
    make(tmp_path, **kw)
    assert koi("run", "image", "--for-project", "--yes") == 0
    docker.calls.clear()


# ------------------------------------------------------------------ the generated file
def text_for(*keys):
    return toolchain_recipes.dockerfile(SHARED, [toolchain_recipes.by_key(k) for k in keys])


def test_every_recipe_is_exact_https_and_has_a_checksum():
    files = [d for r in toolchain_recipes.RECIPES for d in r.files.values()] + list(toolchain_recipes.OPENSSL.values())
    assert all(d.url.startswith("https://") and re.fullmatch(r"[0-9a-f]{64}", d.sha256) for d in files)
    assert len({d.sha256 for d in files}) == len(files) and "latest" not in " ".join(d.url for d in files)
    assert len({r.key for r in toolchain_recipes.RECIPES}) == len(toolchain_recipes.RECIPES)


@pytest.mark.parametrize("key, own, plain", [("java-6", "java6", "java"), ("php-5.6", "php5.6", "php"),
                                             ("python-2.7", "python2.7", "python")])
def test_file_of_one_old_version(key, own, plain):
    text, recipe = text_for(key), toolchain_recipes.by_key(key)
    assert text.startswith(f"FROM {SHARED}\n") and f'LABEL koi.toolchains="{key}"' in text
    for d in recipe.files.values():
        assert d.url in text and f"sum={d.sha256}" in text
    assert text.count("curl -fsSL --proto '=https' --proto-redir '=https'") == text.count("sha256sum -c -") == text.count("url='")
    assert f"/usr/local/bin/{own};" in text and re.search(rf"/usr/local/bin/{plain}(;|\n)", text)
    assert ("JAVA_HOME=/usr/lib/jvm/java-6" in text) == (key == "java-6")
    assert "/usr/local/bin/python3" not in text  # koi's own tools run on Debian's


def test_file_of_a_mix_keeps_every_version_and_the_oldest_is_the_default():
    text = text_for("java-8", "node-14", "python-2.7", "java-6", "php-5.6")
    assert 'LABEL koi.toolchains="java-6 java-8 python-2.7 php-5.6 node-14"' in text
    assert "java-6/bin/java /usr/local/bin/java;" in text and "java-8/bin/java /usr/local/bin/java8;" in text
    assert "java-8/bin/java /usr/local/bin/java;" not in text and text.count("ENV JAVA_HOME=") == 1
    assert "/usr/local/bin/node14" in text and not re.search(r"/usr/local/bin/(node|npm)[; \n]", text)  # the agent CLIs' own
    assert text.count("# OpenSSL") == 2 and text.count("apt-get update") == 1


def test_steps_are_valid_shell():
    for step in re.findall(r"^RUN (.*?)(?:\n\n|\Z)", text_for(*[r.key for r in toolchain_recipes.RECIPES]), re.S | re.M):
        assert REAL(["sh", "-n", "-c", step.replace("\\\n", "\n")], capture_output=True).returncode == 0, step


def test_choice_of_recipes():
    def chosen(*wanted):
        recipes, without = toolchains.recipes_for([toolchains.Need(*w, "x") for w in wanted])
        return [r.key for r in recipes], [n.wanted for n in without]

    assert chosen(("php", ">=5.3", "range")) == (["php-5.6"], [])
    assert chosen(("php", ">=5.3", "range"), ("php", "7.4", "pin")) == (["php-7.4"], [])  # one is enough
    assert chosen(("java", "5", "level")) == (["java-6"], [])
    assert chosen(("php", "5.3", "pin"), ("ruby", "1.9", "pin")) == ([], ["5.3", "1.9"])
    assert chosen(("python", "3.6", "pin")) == ([], ["3.6"])  # crashes when built with the compiler of the agent image


# ------------------------------------------------------------------ asking and building
def test_nothing_changes_before_a_yes(tmp_path, docker, monkeypatch, capsys):
    make(tmp_path)
    files = lambda: sorted(p for p in paths.home().rglob("*") if p.is_file() and p.name != "README.md")  # any command writes it
    koi("get", "config", "tool")  # the first command of all notes which config files it checked
    capsys.readouterr()
    before = files()
    assert koi("run", "image", "--for-project") == 1  # no terminal, no --yes
    said = capsys.readouterr()
    assert "add --yes" in said.err and "Java 6: 6.0.119 from Azul Zulu; the project needs Java 6 (pom.xml)" in said.out
    assert "https://cdn.azul.com/" in said.out and f"FROM {SHARED}" in said.out
    monkeypatch.setattr("koi.prompt.interactive", lambda args=None: True)
    monkeypatch.setattr("koi.prompt.confirm", lambda *a, **k: False)
    assert koi("run", "image", "--for-project") == 0
    assert "nothing was built or changed" in capsys.readouterr().out
    assert docker.builds() == [] and image_of() == SHARED
    assert files() == before


def test_yes_builds_checks_and_uses_it_for_this_project_only(tmp_path, docker, capsys):
    make(tmp_path, "other", {})
    make(tmp_path)
    assert koi("run", "image", "--for-project", "--yes") == 0
    assert image_of() == OWN and image_of("other") == SHARED
    assert docker.has(OWN) == ["java-6", "python-2.7", "php-5.6"] and docker.has(SHARED) == []
    assert docker.images[OWN]["labels"][project_image.BASE] == docker.images[SHARED]["id"]
    asked = [c[c.index("--entrypoint") + 1] for c in docker.calls if "--entrypoint" in c and OWN + "-new" in c]
    assert sorted(set(asked)) == ["claude", "java", "java6", "javac6", "php", "php5.6", "python", "python2.7"]
    assert f"{OWN}-new" not in docker.images
    assert "for old only" in capsys.readouterr().out


@pytest.mark.parametrize("fails", [{"build": 1}, {"breaks": "java6"}, {"breaks": "php"}, {"breaks": "javac6"}])
def test_a_failed_build_changes_nothing(tmp_path, monkeypatch, fails, capsys):
    built(tmp_path, use(monkeypatch, good := Docker()), files={"pom.xml": POM})
    old_text, old_id = project_image.read("old"), good.images[OWN]["id"]
    for key, value in fails.items():
        setattr(good, key, value)
    (config.load("old").repo / "composer.json").write_text(MIX["composer.json"])  # now the project needs PHP too
    assert koi("run", "image", "--for-project", "--yes") == 1
    assert "the old image was kept" in capsys.readouterr().err
    assert good.images[OWN]["id"] == old_id and project_image.read("old") == old_text and image_of() == OWN


def test_a_failed_first_build_keeps_the_shared_image(tmp_path, monkeypatch, capsys):
    use(monkeypatch, fake := Docker(build=1))
    make(tmp_path)
    assert koi("run", "image", "--for-project", "--yes") == 1
    assert f"runner.image is still {SHARED}" in capsys.readouterr().err
    assert image_of() == SHARED and OWN not in fake.images and project_image.images() == []


def test_a_failed_retag_keeps_the_old_image_on_every_path(tmp_path, docker):
    built(tmp_path, docker)
    own, shared = docker.images[OWN], docker.images[SHARED]
    docker.no_tag = True
    with pytest.raises(RuntimeError, match="could not give the new image its tag: no space left; the old image was kept"):
        project_image.build("old", project_image.read("old") + "RUN true\n", docker)
    assert not project_image.edited(project_image.read("old"))
    shared["labels"]["koi.code"] = "older"
    build = lambda tag, browser, **kw: docker.call(docker_runner.build_command(tag, browser, **kw))
    with pytest.raises(RuntimeError, match=f"retag {SHARED}-new -> {SHARED} failed; {SHARED} kept: no space left"):
        agent_images.rebuild_stale_image(SHARED, docker, build)
    with pytest.raises(RuntimeError, match=f"could not give the new image the tag {SHARED}: no space left"):
        tool_update.build_and_swap(config.load("old"), SHARED, ["claude"], {"claude": "9.9.9"}, jobs.utcnow(), docker,
                                   lambda *a: "checked")
    assert docker.images == {OWN: own, SHARED: shared}  # the temporary tags are gone too


def test_a_file_that_cannot_be_written_changes_nothing(tmp_path, docker, monkeypatch):
    make(tmp_path)

    def full(*a, **kw):
        raise OSError("disk full")
    monkeypatch.setattr(project_image.filewrite, "atomic_write", full)
    with pytest.raises(RuntimeError, match="disk full; the old image was kept"):
        project_image.build("old", text_for("java-6"), docker)
    assert not docker.builds() and list(docker.images) == [SHARED]


def test_a_second_call_builds_only_after_a_change(tmp_path, docker, capsys):
    make(tmp_path)
    build = lambda: koi("run", "image", "--for-project", "--yes")
    assert build() == 0 and len(docker.builds()) == 1
    capsys.readouterr()
    assert build() == 0 and len(docker.builds()) == 1
    assert f"{OWN} is already built from" in capsys.readouterr().out
    file = paths.project_image_file("old")
    file.write_text(file.read_text() + "RUN true\n")  # the owner edited it
    assert build() == 0 and len(docker.builds()) == 2
    assert build() == 0 and len(docker.builds()) == 2
    docker.shared(SHARED, "2.1.400", "new")  # another shared image below it
    assert build() == 0 and len(docker.builds()) == 3
    assert koi("set", "config", "runner.image", SHARED) == 0  # built, but not in use
    assert build() == 0 and image_of() == OWN


def test_a_version_without_a_recipe_is_named(tmp_path, docker, capsys):
    make(tmp_path, files={"composer.json": '{"require": {"php": "5.3.*"}}'})
    assert koi("run", "image", "--for-project", "--yes") == 1
    said = capsys.readouterr().out
    assert "no recipe for PHP 5.3.* (composer.json)" in said and "`runner.image`" in said
    assert docker.builds() == [] and image_of() == SHARED


def test_an_edited_file_is_kept(tmp_path, docker, capsys):
    built(tmp_path, docker)
    file = paths.project_image_file("old")
    file.write_text(file.read_text() + "\nRUN apt-get install -y maven\n")
    mine = file.read_text()
    assert koi("run", "image", "--for-project", "--yes") == 0
    assert file.read_text() == mine and "you edited it" in capsys.readouterr().out
    assert docker.has(OWN) == ["java-6", "python-2.7", "php-5.6"]


def test_a_foreign_base_in_an_edited_file_is_never_built_over(tmp_path, docker):
    built(tmp_path, docker)
    file = paths.project_image_file("old")
    docker.add("mine:1", labels={}, claude="2.1.355", has=[])
    file.write_text("FROM golang:1 AS tools\n" + file.read_text().replace(f"FROM {SHARED}", "FROM mine:1"))
    assert project_image.base_of(OWN) == SHARED
    before = docker.images["mine:1"]
    assert koi("run", "image") == 0
    assert docker.images["mine:1"] is before and docker.images[OWN]["labels"][project_image.BASE] == before["id"]


def test_refusals(tmp_path, docker, capsys):
    make(tmp_path)
    assert koi("run", "image", "--for-project", "--tag", "x") == 1
    docker.images[SHARED]["labels"]["koi.code"] = ""
    assert koi("run", "image", "--for-project", "--yes") == 1
    assert "koi did not build" in capsys.readouterr().err
    make(tmp_path, "local", MIX, "runner: {kind: local}\n")
    assert koi("run", "image", "--for-project", "--yes", project="local") == 1
    assert "run on this machine" in capsys.readouterr().err and docker.builds() == []


# ------------------------------------------------------------------ rebuilds keep the versions
KEYS = ["java-6", "python-2.7", "php-5.6"]


def current(docker):
    return docker.images[OWN]["labels"][project_image.BASE] == docker.images[SHARED]["id"]


def test_koi_run_image_builds_the_shared_one_then_the_projects(tmp_path, docker):
    built(tmp_path, docker)
    assert koi("run", "image") == 0
    assert [c[c.index("-t") + 1] for c in docker.builds()] == [SHARED, f"{OWN}-new"]
    assert docker.has(OWN) == KEYS and docker.has(SHARED) == [] and current(docker)


def test_the_idle_rebuild(tmp_path, docker):
    built(tmp_path, docker)
    for image in (SHARED, OWN):
        docker.images[image]["labels"]["koi.code"] = "older"
    out = agent_images.rebuild_stale_image(OWN, docker, build=lambda tag, browser, **kw: docker.call(
        docker_runner.build_command(tag, browser, **kw)))
    assert "koi-agent:latest: rebuilt" in out and f"{OWN}: built on" in out
    assert docker.has(OWN) == KEYS and current(docker)
    assert docker.images[OWN]["labels"]["koi.code"] == docker_runner.agent_image_hash()
    docker.calls.clear()
    assert agent_images.rebuild_stale_image(OWN, docker).endswith(f"{OWN}: up to date") and not docker.builds()


def test_tool_update(tmp_path, docker, monkeypatch):
    built(tmp_path, docker)
    monkeypatch.setattr("koi.tool_smoke.check", lambda cfg, image, versions, run: "checked")
    monkeypatch.setattr(tool_update.build_and_swap, "__defaults__", (lambda cfg, image, versions, run: "checked",))
    out = tool_update.update(config.load("old"), run=docker, fetch=lambda tool: "9.9.9")
    assert "claude 2.1.355 -> 9.9.9" in out and f"{OWN}: built on {SHARED}" in out
    assert docker.images[OWN]["claude"] == "9.9.9" and docker.has(OWN) == KEYS
    assert tool_update.last(SHARED)["versions"] == {"claude": "9.9.9"} and tool_update.last(OWN) == {}


def test_a_tool_update_of_another_project_reaches_the_image_too(tmp_path, docker):
    built(tmp_path, docker)
    docker.shared(SHARED, "9.9.9", docker_runner.agent_image_hash())
    out = tool_update.update(config.load("old"), run=docker, fetch=lambda tool: "9.9.9")
    assert "up to date" in out and docker.images[OWN]["claude"] == "9.9.9" and docker.has(OWN) == KEYS


def test_koi_update_and_image_refresh(tmp_path, docker, monkeypatch):
    built(tmp_path, docker)
    docker.images[SHARED]["labels"]["koi.code"] = "older"
    done = agent_images.rebuild_agent_images(docker, lambda tag, **kw: docker.call(docker_runner.build_command(tag, **kw)), lambda m: None)
    assert done == [SHARED] and docker.has(OWN) == KEYS and current(docker)
    docker.shared(SHARED, "2.1.355", docker_runner.agent_image_hash())
    monkeypatch.setattr(image_refresh, "_base", lambda cfg, image, *a: f"{image} looked at")
    monkeypatch.setattr(image_refresh, "_build_ahead", lambda *a: "")
    out = image_refresh.refresh(config.load("old"), jobs.utcnow() + dt.timedelta(minutes=30), docker)
    assert out.startswith(f"{SHARED} looked at; {OWN}: built on") and current(docker)


def test_a_failed_rebuild_or_a_lost_file_keeps_the_image(tmp_path, docker):
    built(tmp_path, docker)
    before = docker.images[OWN]
    docker.shared(SHARED, "9.9.9", docker_runner.agent_image_hash())
    docker.build = 1
    with pytest.raises(RuntimeError, match="the build failed: E: boom; the old image was kept"):
        agent_images.rebuild_stale_image(OWN, docker)
    paths.project_image_file("old").unlink()
    with pytest.raises(RuntimeError, match="is gone; the image was kept"):
        agent_images.rebuild_stale_image(OWN, docker)
    assert docker.images[OWN] is before


def test_an_image_of_the_same_name_that_koi_did_not_make_for_the_project(tmp_path, docker):
    make(tmp_path, extra=f"runner: {{image: '{OWN}'}}\n")
    docker.shared(OWN, "2.1.355", docker_runner.agent_image_hash())  # `koi run image --tag` of before
    assert project_image.owner(OWN) is None and project_image.base_of(OWN) == OWN


def test_tags():
    assert project_image.tag("old") == OWN
    assert project_image.tag("a..b") != project_image.tag("a-b") and re.fullmatch(r"koi-agent-a-b-\w{8}:latest", project_image.tag("a..b"))


def test_uninstall_removes_project_images_and_no_similar_ones(tmp_path):
    def run(cmd, **kw):
        own = "label=koi.project" in cmd
        return SimpleNamespace(returncode=0, stdout=f"{OWN}\n" + ("" if own else f"{SHARED}\nkoi-agent-mine:1\n") if cmd[1] == "images" else "")

    found = lifecycle.discover(run)
    steps = lifecycle.plan_uninstall(None, tmp_path, run=run, **{k: found[k] for k in ("images", "project_images")})
    assert f"remove images: {OWN}, {SHARED}" in [s.description for s in steps]


# ------------------------------------------------------------------ prompt and Needs you
def test_agents_are_told_the_names(tmp_path, docker):
    built(tmp_path, docker, files={**MIX, ".nvmrc": "14\n"}, extra="code: {small_changes: true}\n")
    cfg = config.load("old")
    for role in ("builder", "resolver"):
        block = small_changes.for_run(cfg, cfg.repo, role, None, lambda *a: None)
        assert "`java` and `java6` are Java 6" in block and "`python` and `python2.7` are Python 2.7" in block
        assert "`node14` is Node 14" in block and "`node` is the agent tools' own" in block
    cfg.runner.image = SHARED
    assert "Language versions" not in small_changes.for_run(cfg, cfg.repo, "builder", None, lambda *a: None)


def rows(cfg):
    store, board = cli._stores(cfg)
    return [n for n in needs.items(cfg, store, board.tickets()) if n.kind == "image"]


def test_one_row_until_someone_decides(tmp_path, docker, capsys):
    cfg = make(tmp_path)
    assert rows(cfg) == []
    assert "needs Java 6" in image_need.look(cfg)
    [row] = rows(cfg)
    assert row.command == "koi -p old run image --for-project" and "has none of them" in row.text and not row.waits
    assert koi("describe", "todo", "IMAGE") == 0 and "Java 6 (pom.xml)" in capsys.readouterr().out
    assert koi("approve", "IMAGE") == 1 and docker.builds() == []
    assert koi("delete", "todo", "IMAGE", "versions") == 0
    image_need.look(cfg)
    assert rows(cfg) == []
    (cfg.repo / ".nvmrc").write_text("14\n")  # something else is missing now
    image_need.look(cfg)
    assert len(rows(cfg)) == 1
    assert koi("run", "image", "--for-project", "--yes") == 0
    assert rows(config.load("old")) == []
    image_need.look(config.load("old"))
    assert rows(config.load("old")) == []


def test_the_row_for_versions_koi_cannot_add_and_without_docker(tmp_path, docker, monkeypatch):
    cfg = make(tmp_path, files={".ruby-version": "1.9.3\n"})
    image_need.look(cfg)
    assert rows(cfg)[0].command == "koi describe todo IMAGE versions" and "no recipe for Ruby 1.9" in rows(cfg)[0].raw["why"]
    saved = json.loads(paths.image_need_json("old").read_text())
    monkeypatch.setattr(toolchain_image, "installed", lambda image, run=None: None)
    assert "not checked" in image_need.look(cfg)
    assert json.loads(paths.image_need_json("old").read_text()) == saved


def test_dashboard_row_and_dismiss(tmp_path, docker):
    from koi.web import api_activity

    cfg = make(tmp_path)
    image_need.look(cfg)
    [row] = [a for a in api_activity.actions_view()["actions"] if a.get("kind") == "image"]
    assert row["ticket"] == "IMAGE" and row["how"].endswith("--for-project") and row["rank"] == 2
    assert api_activity.resolve_action("IMAGE", "versions", {"project": "old"})["ok"]
    assert rows(cfg) == []
