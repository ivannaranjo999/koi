"""Find, without AI, how a repo tests itself in CI and which runtime versions CI covers.

Pure and stdlib + PyYAML. Malformed files never raise: the result is just `found=False`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

_INSTALL = re.compile(r"\b(pip3? install|python3? -m pip install|npm (ci|install|i)|yarn install|pnpm install|"
                      r"poetry install|uv (sync|pip install)|bundle install|go mod download)\b|\byarn\s*$")
_TEST = re.compile(r"\b(pytest|npm (run )?test|npm t|yarn test|pnpm test|cargo test|go test|make test|tox|"
                   r"python3? -m unittest)\b")
_LINT = re.compile(r"\b(ruff|flake8|pylint|mypy|eslint|black|isort|golangci-lint|cargo (clippy|fmt)|prettier)\b")
_NOT_RUN = ("cd ", "export ", "echo ", "if ", "which ", "command -v ")  # these may name a test tool but run no tests
_SETUP = {"actions/setup-python": ("python", "python-version"), "actions/setup-node": ("node", "node-version"),
          "actions/setup-go": ("go", "go-version")}
_MATRIX = {"python-version": "python", "node-version": "node", "go-version": "go"}
_IMAGE = re.compile(r"^(python|node|golang):([0-9][0-9.]*)")
# the language of an official Docker image; `detect_ci` reads only those of `_IMAGE`
IMAGE_NAME = {"python": "python", "node": "node", "golang": "go", "php": "php", "ruby": "ruby", "openjdk": "java",
              "eclipse-temurin": "java", "amazoncorretto": "java"}
# `versions` also reads these; `detect_ci` leaves them out, because `koi run ci-check` cannot install them.
_ALL_SETUP = {**_SETUP, "actions/setup-java": ("java", "java-version"), "shivammathur/setup-php": ("php", "php-version"),
              "actions/setup-ruby": ("ruby", "ruby-version"), "ruby/setup-ruby": ("ruby", "ruby-version")}
_ALL_MATRIX = {**_MATRIX, "java-version": "java", "java": "java", "php-version": "php", "php": "php",
               "ruby-version": "ruby", "ruby": "ruby"}
_TRAVIS = {"python": "python", "node_js": "node", "go": "go", "jdk": "java", "php": "php", "rvm": "ruby"}


@dataclass
class CiInfo:
    source: str = "none"
    install: list[str] = field(default_factory=list)
    test: list[str] = field(default_factory=list)
    runtimes: dict[str, list[str]] = field(default_factory=dict)
    found: bool = False


def _add(d: dict[str, list[str]], name: str, vals) -> None:
    items = vals if isinstance(vals, list) else [vals]
    for v in items:
        s = str(v).strip()
        if s and "${{" not in s and s not in d.setdefault(name, []):
            d[name].append(s)
    if not d.get(name):
        d.pop(name, None)


def _classify(script: str, info: CiInfo) -> None:
    script = re.sub(r"\s*\\\r?\n\s*", " ", str(script))  # join `\` continuation lines
    for raw in script.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        for part in (p.strip() for p in re.split(r"&&|;", line)):
            part = re.sub(r"^(then|else|do)\s+", "", part)  # `if ...; then pytest; fi`
            if not part or part.startswith(_NOT_RUN) or part.endswith("--version"):
                continue
            if _INSTALL.search(part):
                if part not in info.install:
                    info.install.append(part)
            elif _TEST.search(part) and not _LINT.search(part):
                if part not in info.test:
                    info.test.append(part)


class _Loader(yaml.SafeLoader):
    """SafeLoader without the float resolver, so an unquoted `3.10` stays "3.10" (not 3.1)."""


# New dict with new lists: SafeLoader's shared table stays untouched for the rest of the process.
_Loader.yaml_implicit_resolvers = {
    ch: [(tag, rx) for tag, rx in resolvers if tag != "tag:yaml.org,2002:float"]
    for ch, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
# Custom tags (GitLab's `!reference [job, script]`) read as empty instead of making the whole file unreadable.
_Loader.add_multi_constructor("!", lambda loader, suffix, node: None)


def _load(path: Path):
    try:
        return yaml.load(path.read_text(errors="replace"), Loader=_Loader)
    except (OSError, yaml.YAMLError, ValueError):
        return None


def _from_workflow(doc, info: CiInfo) -> None:
    jobs = doc.get("jobs") if isinstance(doc, dict) else None
    if not isinstance(jobs, dict):
        return
    for job in jobs.values():
        if not isinstance(job, dict):
            continue
        strat = job.get("strategy")
        matrix = strat.get("matrix") if isinstance(strat, dict) else None
        if isinstance(matrix, dict):
            for k, name in _MATRIX.items():
                if k in matrix:
                    _add(info.runtimes, name, matrix[k])
        steps = job.get("steps")
        for step in steps if isinstance(steps, list) else []:
            if not isinstance(step, dict):
                continue
            uses = str(step.get("uses") or "").split("@")[0]
            if uses in _SETUP and isinstance(step.get("with"), dict):
                name, key = _SETUP[uses]
                if step["with"].get(key) is not None:
                    _add(info.runtimes, name, step["with"][key])
            if isinstance(step.get("run"), str):
                _classify(step["run"], info)


def _from_gitlab(doc, info: CiInfo) -> None:
    if not isinstance(doc, dict):
        return

    def image(v):
        v = v.get("name") if isinstance(v, dict) else v
        m = _IMAGE.match(str(v or ""))
        if m:
            _add(info.runtimes, IMAGE_NAME[m.group(1)], m.group(2))

    image(doc.get("image"))
    for key, job in doc.items():
        if not isinstance(job, dict):
            continue
        image(job.get("image"))
        for sk in ("before_script", "script"):
            s = job.get(sk)
            if isinstance(s, list):
                _classify("\n".join(x for x in s if isinstance(x, str)), info)
            elif isinstance(s, str):
                _classify(s, info)


def _workflow_files(repo: Path) -> list[Path]:
    wf = repo / ".github" / "workflows"
    return sorted(wf.glob("*.y*ml")) if wf.is_dir() else []


def test_workflows(repo: Path) -> set[str]:
    """The GitHub workflow files that run a test command, as paths in the repo."""
    out = set()
    for f in _workflow_files(Path(repo)):
        info = CiInfo()
        _from_workflow(_load(f), info)
        if info.test:
            out.add(f.relative_to(repo).as_posix())
    return out


def ci_test_command(repo: Path) -> tuple[str, str] | None:
    """The first test command a CI file runs and that file's path in the repo; no fallback guesses."""
    repo = Path(repo)
    for f, read in [(w, _from_workflow) for w in _workflow_files(repo)] + [(repo / ".gitlab-ci.yml", _from_gitlab)]:
        info = CiInfo()
        read(_load(f), info)
        if info.test:
            return info.test[0], f.relative_to(repo).as_posix()
    return None


def _fallback(repo: Path, has_ci_file: bool = False) -> CiInfo:
    from koi.detect import detect_verify_source
    try:
        cmd, src = detect_verify_source(repo)
    except Exception:  # noqa: BLE001
        cmd, src = None, None
    if not cmd:
        return CiInfo()
    label = (src or "fallback").replace("from ", "", 1)
    if not has_ci_file:
        label += " (no CI file)"
    return CiInfo(source=label, test=[cmd])


def detect_ci(repo: Path) -> CiInfo:
    repo = Path(repo)
    try:
        info = CiInfo()
        files = _workflow_files(repo)
        used = []
        for f in files:
            before = (len(info.test), len(info.install), len(info.runtimes))
            _from_workflow(_load(f), info)
            if before != (len(info.test), len(info.install), len(info.runtimes)):
                used.append(f.relative_to(repo).as_posix())
        gl = repo / ".gitlab-ci.yml"
        if not info.test and gl.is_file():
            _from_gitlab(_load(gl), info)
            if info.test or info.runtimes:
                used.append(".gitlab-ci.yml")
        if info.test:
            info.source = ", ".join(used)
            info.found = True
            return info
        fb = _fallback(repo, has_ci_file=bool(files) or gl.is_file())
        fb.runtimes = info.runtimes
        fb.install = info.install
        return fb
    except Exception:  # noqa: BLE001
        return CiInfo()


def _scalars(value) -> list[str]:
    """The plain values of a YAML node. Nested nodes are left out: aliases can make them huge."""
    items = value if isinstance(value, list) else [value]
    return [str(v).strip() for v in items if isinstance(v, (str, int)) and not isinstance(v, bool)]


def _workflow_versions(doc):
    jobs = doc.get("jobs") if isinstance(doc, dict) else None
    for job in jobs.values() if isinstance(jobs, dict) else []:
        if not isinstance(job, dict):
            continue
        strategy = job.get("strategy")
        matrix = strategy.get("matrix") if isinstance(strategy, dict) else None
        if isinstance(matrix, dict):
            for key, lang in _ALL_MATRIX.items():
                yield from ((lang, v) for v in _scalars(matrix.get(key)))
        steps = job.get("steps")
        for step in steps if isinstance(steps, list) else []:
            if isinstance(step, dict) and isinstance(step.get("with"), dict):
                uses = str(step.get("uses") or "").split("@")[0]
                if uses in _ALL_SETUP:
                    lang, key = _ALL_SETUP[uses]
                    yield from ((lang, v) for v in _scalars(step["with"].get(key)))


def _travis_versions(doc):
    if not isinstance(doc, dict):
        return
    blocks = [doc]
    for key in ("matrix", "jobs"):
        include = doc[key].get("include") if isinstance(doc.get(key), dict) else None
        blocks += [b for b in include if isinstance(b, dict)] if isinstance(include, list) else []
    for block in blocks:
        for key, lang in _TRAVIS.items():
            yield from ((lang, v) for v in _scalars(block.get(key)))


def _gitlab_images(doc):
    if not isinstance(doc, dict):
        return
    for block in [doc, *[v for v in doc.values() if isinstance(v, dict)]]:
        image = block.get("image")
        image = image.get("name") if isinstance(image, dict) else image
        if isinstance(image, str):
            yield image


def version_files(repo: Path) -> list[Path]:
    """The CI files `versions` reads."""
    return [*_workflow_files(repo), repo / ".gitlab-ci.yml", repo / ".travis.yml"]


def versions(path: Path) -> tuple[list[tuple[str, str]], list[str]]:
    """What one CI file says about language versions: (language, version) pairs and the Docker images it names."""
    doc = _load(path)
    if path.name == ".travis.yml":
        return list(_travis_versions(doc)), []
    if path.name == ".gitlab-ci.yml":
        return [], list(_gitlab_images(doc))
    return list(_workflow_versions(doc)), []
