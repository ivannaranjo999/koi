"""The agent image of one project: the shared agent image plus the language versions only this project needs and the
tools it declares (`koi.project_tools`).

Its Dockerfile is in `~/.koi` (`paths.project_image_file`), made by `toolchain_recipes.dockerfile` and kept when the
owner edited it. Declared tools get into it only after a person's yes, through `koi run image --for-project` or the row in
Needs you (`koi.tool_approval`); rebuilds read the file, never the declaration, and the copies of a tool's own files beside
it (`koi.tool_files`).

The image is told apart by its tag and its labels: `koi.project`, `koi.base` (the id of the shared image it was built
on) and `koi.file` (hash of the Dockerfile); the other koi labels come from the shared image. The shared image is never
built from this file, and this image never from the shared Dockerfile: every rebuild goes base first (`base_of`), then
`rebuild`.

Callers in the running koi, where jobs build on several threads, hold `agent_images.BUILD_LOCK` around `build` and
`rebuild`; a CLI command that builds on its one thread needs no lock."""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
from dataclasses import dataclass, field

from koi import agent_images, filewrite, paths, project_tools, tool_files, tool_secrets, tool_smoke, tool_update
from koi import toolchain_recipes, toolchains
from koi import config as config_mod

PROJECT, BASE, FILE = "koi.project", "koi.base", "koi.file"  # labels
SHARED = f"{agent_images.AGENT_IMAGE_REPO}:latest"
BUILD_MINUTES = 60  # old versions are compiled
CHECK_SECONDS = 50  # for the check command of one project tool
_HEAD = "# Made by koi. Edit it as you like: koi then keeps it. sha256="
_REPOSITORY = re.compile(r"[a-z0-9]+(?:(?:\.|__?|-+)[a-z0-9]+)*")  # what Docker takes as a name


# ------------------------------------------------------------------ which image is whose
def tag(project: str) -> str:
    name = project
    if not _REPOSITORY.fullmatch(name):  # a project may be called `a..b`; the hash keeps two such names apart
        name = re.sub(r"[^a-z0-9]+", "-", name).strip("-") + "-" + _hash(project)[:8]
    return f"{agent_images.AGENT_IMAGE_REPO}-{name}:latest"


def _label(image: str, key: str, run) -> str:
    try:
        found = agent_images.image_label(image, run, key) or ""
    except (OSError, subprocess.SubprocessError):  # the dashboard has no Docker
        return ""
    return "" if found == "<no value>" else found


def owner(image: str, run=subprocess.run) -> str | None:
    """The project this image was made for; None for the shared image and images of the user. The label decides when the
    file is gone: such an image must not be rebuilt from the shared Dockerfile."""
    name = next((n for n in config_mod.projects() if tag(n) == image), None)
    if name and (paths.project_image_file(name).is_file() or _label(image, PROJECT, run) == name):
        return name
    return None


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def read(project: str) -> str:
    try:
        return paths.project_image_file(project).read_text()
    except OSError:
        return ""


def _base_in(text: str) -> str:
    """What the file starts from: its last FROM, the ones before it are stages an owner added."""
    found = re.findall(r"^FROM\s+(?:--\S+\s+)*(\S+)", text, re.MULTILINE | re.IGNORECASE)
    return found[-1] if found else SHARED


def _shared_in(text: str, run) -> str:
    """The shared agent image of the file. An owner may start from another image: koi must never build over that one."""
    base = _base_in(text)
    return base if base == SHARED or _label(base, "koi.code", run) else SHARED


def base_of(image: str, run=subprocess.run) -> str:
    """The shared image below a project's image; any other image itself."""
    name = owner(image, run)
    return _shared_in(read(name), run) if name else image


# ------------------------------------------------------------------ the file
def edited(text: str) -> bool:
    """The owner changed the file (or wrote it): koi leaves it alone."""
    head, _, body = text.partition("\n")
    return bool(text) and head != _HEAD + _hash(body)


def render(base: str, recipes: list[toolchain_recipes.Recipe], tools: list[project_tools.ProjectTool] | None = None,
           files: dict[str, str] | None = None) -> str:
    body = toolchain_recipes.dockerfile(base, recipes, project_tools.steps(tools or [], files))
    return f"{_HEAD}{_hash(body)}\n{body}"


def recipes_in(text: str) -> list[toolchain_recipes.Recipe]:
    """The versions a file names in its `koi.toolchains` label."""
    m = re.search(r'^LABEL koi\.toolchains="?([^"\n]*)', text, re.MULTILINE)
    return [r for key in (m[1].split() if m else []) if (r := toolchain_recipes.by_key(key))]


class OwnImage(RuntimeError):
    """`runner.image` is an image of the user: koi never builds on it."""


class BuildFailed(RuntimeError):
    """`output`: the last lines Docker printed, when koi read them."""

    def __init__(self, text: str, output: str = ""):
        super().__init__(text)
        self.output = output


@dataclass(frozen=True)
class Plan:
    """What koi would build for a project."""
    base: str
    text: str = ""  # the Dockerfile; "" when there is nothing to build
    edited: bool = False
    lacking: list[toolchains.Need] = field(default_factory=list)  # what the shared image does not have
    without: list[toolchains.Need] = field(default_factory=list)  # of these: no recipe
    files: dict[str, tool_files.Bundle] = field(default_factory=dict)  # {project tool: its own files as they are now}

    @property
    def recipes(self) -> list[toolchain_recipes.Recipe]:
        return recipes_in(self.text)

    @property
    def hashes(self) -> dict[str, str]:
        return {name: b.hash for name, b in self.files.items()}


def plan(cfg, run=subprocess.run, new_versions: bool = True) -> Plan:
    """Reads only. RuntimeError with one sentence when koi cannot say. `new_versions` False: only the language versions
    the project's file already has, for a yes that was about the declared tools alone."""
    base = base_of(cfg.runner.image, run)
    try:
        code = agent_images.image_label(base, run)
    except OSError:
        raise RuntimeError("Docker is not available") from None
    if code is None:
        raise RuntimeError(f"the agent image {base} is not built here (or Docker does not run): `koi run image` first")
    if code in ("", "<no value>"):
        raise OwnImage(f"`runner.image` is {base}, an image koi did not build: add the versions there, or go back to "
                       "koi's own first (`koi set config runner.image --default`)")
    lacking = toolchains.missing(toolchains.needs(cfg.repo), base, run)
    if lacking is None:
        raise RuntimeError(f"could not ask {base} which versions it has")
    recipes, without = toolchains.recipes_for(lacking)
    now, tools = read(cfg.name), cfg.project_tools
    files = tool_files.read(tools, cfg.repo)
    if edited(now):
        return Plan(_base_in(now), now, True, lacking, without, files)
    if not new_versions:
        recipes = [r for r in recipes if r in recipes_in(now)]
    text = render(base, recipes, tools, {name: b.hash for name, b in files.items()}) if recipes or tools else ""
    return Plan(base, text, False, lacking, without, files)


# ------------------------------------------------------------------ building
def current(project: str, text: str, run=subprocess.run) -> bool:
    """The project's image was built from exactly this file, on the shared image of today."""
    image, base_id = tag(project), tool_update.id_and_tags(_base_in(text), run)[0]
    return bool(base_id) and _label(image, BASE, run) == base_id and _label(image, FILE, run) == _hash(text)


def already(cfg, plan: Plan) -> str:
    """The sentence when the project's image was built from this plan and is in use, so there is nothing to build;
    "" when a build is needed."""
    image = tag(cfg.name)
    if cfg.runner.image != image or not current(cfg.name, plan.text):
        return ""
    return f"{image} is already built from {paths.project_image_file(cfg.name)} and in use; nothing to build"


def _in_image(image: str, command: list[str], run, seconds: int, options: tuple[str, ...] = ()) -> tuple[int, str]:
    """(exit code, what it said on one line) of one check command in a throwaway container without a network."""
    p = run(["docker", "run", "--rm", "--network", "none", *options, "--entrypoint", command[0], image, *command[1:]],
            capture_output=True, text=True, timeout=seconds)
    return p.returncode, " ".join(f"{p.stdout or ''} {p.stderr or ''}".split())


def _check(image: str, shared: str, recipes: list[toolchain_recipes.Recipe], tools: dict[str, str], run) -> None:
    """Every version answers under its names, the check of every project tool ({name: command}) succeeds, and the agent
    CLIs are the ones of the shared image."""
    for command, says in toolchain_recipes.checks(recipes):
        code, said = _in_image(image, command, run, 60)
        if code != 0 or says not in said:
            raise RuntimeError(f"`{' '.join(command)}` in the new image does not say {says.strip(chr(34))}: {said[:200]}")
    as_agents = ("--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp")  # no root, as in a run
    for name, command in tools.items():
        code, said = _in_image(image, ["timeout", "-k", "5", str(CHECK_SECONDS), "sh", "-c", command],  # ends the container too
                               run, CHECK_SECONDS + 30, as_agents)
        if code != 0:
            said = said[-200:]
            why = f"takes longer than {CHECK_SECONDS} seconds" if code in (124, 137) else f"fails (exit code {code})"
            raise RuntimeError(f"project tool {name}: its check `{project_tools.shown(command)}` {why} in the new image"
                               + (f": {said}" if said else ""))
    from koi import image_tools

    for tool in image_tools.label_tools(_label(shared, "koi.tools", run)):
        want, got = tool_smoke.installed(shared, tool, run)[0], tool_smoke.installed(image, tool, run)[0]
        if want != got:
            raise RuntimeError(f"{tool} is {got or 'not working'} in the new image, not {want}")


def _docker_build(text: str, secrets: dict[str, str], command: list[str], run, timeout: float, show: bool):
    """One `docker build`; with `secrets`, `run` is a `tool_secrets.Hidden`."""
    command = [*command[:2], *tool_secrets.options(secrets), *command[2:]]
    mounts = secrets or project_tools.files_in(text)
    kw = {"text": True, "timeout": timeout, **({"env": tool_secrets.environment(secrets)} if mounts else {})}
    if show:
        return (run.live if secrets else run)(command, **kw)
    return run(command, capture_output=True, **kw)


def build(project: str, text: str, run=subprocess.run, timeout: float = BUILD_MINUTES * 60, show: bool = False,
          files: dict[str, tool_files.Bundle] | None = None) -> str:
    """Build `text` under a temporary tag, check it and give it the project's tag. RuntimeError: it was no good, and the
    old image and file are as before (a first file stays, so its owner can edit it). `show`: Docker's output on the terminal.
    `files`: what a person just said yes to; a rebuild has none and uses the approved copies. Secrets go to every `text`:
    the caller knows that a person said yes to it."""
    file, image, base = paths.project_image_file(project), tag(project), _base_in(text)
    before = read(project)
    base_id = tool_update.id_and_tags(base, run)[0]
    if not base_id:
        raise RuntimeError(f"the agent image {base} is not built here: `koi run image` first; {image} was not changed")
    try:
        checks = project_tools.checks_in(text)
        secrets = tool_secrets.values(project, project_tools.secrets_in(text))
    except (OSError, RuntimeError, ValueError) as e:
        raise RuntimeError(f"{image}: {e}; the old image was kept") from None
    new, copies = f"{image}-new", file.parent / "files"
    say = tool_secrets.Hidden(run, secrets) if secrets else run
    written = done = False
    try:
        if text != before:
            filewrite.atomic_write(file, text)
            written = True
        tool_files.provide(copies, project_tools.files_in(text), files or {})
        with agent_images.replacing(image, new, run) as swap_in:
            command = ["docker", "build", "--label", f"{PROJECT}={project}", "--label", f"{BASE}={base_id}",
                       "--label", f"{FILE}={_hash(text)}", "-t", new, str(file.parent)]
            p = _docker_build(text, secrets, command, say, timeout, show)
            if p.returncode != 0:
                why = " ".join((p.stderr or p.stdout or "").split())[-400:]
                raise BuildFailed("the build failed" + (f": {why}" if why else ""), _tail(p.stderr or p.stdout or ""))
            _check(new, _shared_in(text, run), recipes_in(text), checks, say)
            old = tool_update.id_and_tags(image, run)[0]
            swap_in("could not give the new image its tag")
            done = True
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{image}: it took too long; the old image was kept") from None
    except (OSError, RuntimeError) as e:
        raise BuildFailed(f"{image}: {e}; the old image was kept", getattr(e, "output", "")) from None
    finally:
        if written and not done and before:
            filewrite.atomic_write(file, before)
        tool_files.tidy(copies, project_tools.files_in(read(project)))
    tool_update.drop_untagged(old, run)
    return f"{image}: built on {base}"


def _tail(output: str) -> str:
    return "\n".join(project_tools.shown(line) for line in output.strip().split("\n")[-30:])[-3000:]


def build_and_use(cfg, plan: Plan, decided: bool = False, show: bool = False) -> str:
    """Build a plan a person said yes to and set `runner.image` of this project to it. RuntimeError: the image in use
    stays. `decided`: the yes was about the language versions too, so what is still missing is known."""
    from koi import image_need, settings

    image = tag(cfg.name)
    try:
        done = build(cfg.name, plan.text, show=show, files=plan.files)
    except RuntimeError as e:
        raise BuildFailed(f"{e}, and runner.image is still {cfg.runner.image}", getattr(e, "output", "")) from None
    try:
        settings.set_value("project", cfg.name, "runner.image", image)
    except (OSError, ValueError) as e:
        raise RuntimeError(f"the image is ready but the setting was not saved: {e}. Set it: koi set config runner.image {image}") from None
    cfg.runner.image = image
    image_need.record(cfg, image, toolchains.report(cfg.repo, "docker", image), decided=decided)
    return done


def rebuild(image: str, run=subprocess.run, timeout: float = BUILD_MINUTES * 60, show: bool = False) -> str:
    """Build a project's image again from its own file when the shared image below it changed; "" when `image` is not a
    project's, is not built yet or is current. RuntimeError: it failed, the old image stays."""
    project = owner(image, run)
    if project is None or agent_images.image_label(image, run) is None:
        return ""
    text = read(project)
    if not text:
        raise RuntimeError(f"{image}: its file {paths.project_image_file(project)} is gone; the image was kept "
                           f"(`koi -p {project} run image --for-project` makes it again)")
    if _label(image, BASE, run) == tool_update.id_and_tags(_base_in(text), run)[0]:
        return ""
    if project_tools.secrets_in(text) and _label(image, FILE, run) != _hash(text):  # others can write the file, kAI too
        raise RuntimeError(f"{image}: its Dockerfile asks for secrets and was changed since the image was built; the image "
                           f"was kept (`koi -p {project} run image --for-project` shows it and asks)")
    return build(project, text, run, timeout, show)


def images() -> list[str]:
    """The image of every project that has its own and uses the Docker runner."""
    out = []
    for name in config_mod.projects():
        try:
            image = config_mod.load(name, with_secrets=False).runner.image
        except Exception:  # noqa: BLE001 - a broken project must not stop the others
            continue
        if image == tag(name) and owner(image) and image not in out:
            out.append(image)
    return out


def rebuild_all(base: str | None, run=subprocess.run, say=print, show: bool = False) -> bool:
    """After a build of the shared image `base` (None: of all of them): every project image on it. False when one failed."""
    ok = True
    for image in images():
        if base is not None and base_of(image, run) != base:
            continue
        try:
            done = rebuild(image, run, show=show)
        except RuntimeError as e:
            ok, done = False, str(e)
        if done:
            say(f"agent image {done}")
    return ok


# ------------------------------------------------------------------ what agents are told
def prompt_line(cfg) -> str:
    """The names of the versions, for a run in the project's own image; "" otherwise."""
    if cfg.runner.kind != "docker" or cfg.runner.image != tag(cfg.name):
        return ""
    recipes = recipes_in(read(cfg.name))
    if not recipes:
        return ""
    plain = toolchain_recipes.defaults(recipes)
    names = [f"`{r.language}` and `{r.command}` are {r.name}" if r in plain else f"`{r.command}` is {r.name}" for r in recipes]
    node = next((r for r in recipes if r.language == "node"), None)
    own = (f" `node` is the agent tools' own: run the project with `node{node.release}` and `npm{node.release}`, or put "
           f"`{node.folder}/bin` first in PATH for a command.") if node else ""
    return f"- Language versions in this image: {', '.join(names)}.{own}"
