"""What the files of a repository say about language versions. Reads only: nothing is run, no XML is parsed.

The files are untrusted text: each has a size limit, and one that cannot be read gives nothing."""
from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from koi import ci, toolchain_spec as spec

MAX_BYTES = 256 * 1024
MAX_CLAIMS = 50  # of one file: more is no real project, and comparing them would take long
# how much a source is trusted, lower is more
VERSION_FILE, CI_FILE, DOCKERFILE, BUILD_FILE = range(4)
# a version used, several of which one is enough, a constraint, the language level the code is built for
PIN, CHOICE, RANGE, LEVEL = "pin", "choice", "range", "level"

_ASDF = {"python": "python", "nodejs": "node", "node": "node", "java": "java", "ruby": "ruby", "php": "php",
         "golang": "go", "go": "go"}
_JDK = re.compile(r"(?:openjdk|oraclejdk|temurin|jdk|corretto)-?(1\.\d|\d{1,2})(?!\d)")
_GRADLE = (re.compile(r"\b(?:source|target)Compatibility\b[ =(]{0,5}(?:JavaVersion\.VERSION_)?[\"']?(\d[\d._]{0,6})"),
           re.compile(r"\bJavaLanguageVersion\.of\( ?(\d{1,2})"))
_POM = re.compile(r"<(maven\.compiler\.(?:source|target|release)|java\.version|jdk\.version|source|target|release)>"
                  r"\s{0,20}(\d{1,2}(?:\.\d{1,2})?)\s{0,20}<")


@dataclass(frozen=True)
class Claim:
    language: str
    text: str
    kind: str
    trust: int
    source: str  # the file, relative to the repository


def read(repo: Path, path: Path) -> str | None:
    """The text of a regular file inside the repository, no larger than MAX_BYTES; else None."""
    try:
        if not path.is_file() or not path.resolve().is_relative_to(repo.resolve()):
            return None
        with path.open("rb") as f:
            data = f.read(MAX_BYTES + 1)
        return None if len(data) > MAX_BYTES else data.decode("utf-8", errors="replace")
    except (OSError, ValueError, RuntimeError):
        return None


def _lines(text: str) -> list[str]:
    return [s for s in (ln.split("#")[0].strip() for ln in text.splitlines()) if s]


def _jdk_name(text: str) -> str:
    """`temurin-17.0.2+8` or `openjdk8` as the plain version; other text unchanged."""
    m = _JDK.search(text)
    return m[1] if m else text


def _one_of(language: str, texts: list[str]):
    """The claim of a list that names supported or allowed versions: the project needs only one of them."""
    found = list(dict.fromkeys(v for v in (spec.pin(language, t) for t in texts) if v))
    if language not in ("java", "node"):  # "3" says nothing next to "3.9"
        found = [v for v in found if not (len(v) == 1 and any(len(o) > 1 and o[:1] == v for o in found))]
    if found:
        shown = ", ".join(spec.show(v) for v in found[:MAX_CLAIMS])
        yield language, shown, CHOICE if len(found) > 1 else PIN


def _version_file(name: str, text: str):
    lines = _lines(text)
    if name == ".tool-versions":
        for words in (ln.split() for ln in lines):
            if lang := _ASDF.get(words[0]):  # asdf takes the first of these that is installed
                yield from _one_of(lang, [_jdk_name(v) if lang == "java" else v for v in words[1:]])
        return
    if name == ".python-version":  # pyenv allows several
        yield from _one_of("python", lines)
        return
    lang = {".ruby-version": "ruby", ".nvmrc": "node", ".java-version": "java"}[name]
    for v in lines[:1]:
        yield lang, v.removeprefix("ruby-") if lang == "ruby" else _jdk_name(v) if lang == "java" else v, PIN


def image_claim(ref: str) -> tuple[str, str] | None:
    """(language, version) of an official Docker image such as `python:2.7-slim` or `maven:3-jdk-8`."""
    name, _, tag = ref.split("@")[0].rpartition(":")
    name = name.removeprefix("docker.io/").removeprefix("library/")
    if name in ("maven", "gradle"):
        m = _JDK.search(tag)
        return ("java", m[1]) if m else None
    version = re.match(r"\d{1,4}(?:\.\d{1,6}){0,3}", tag)
    return (ci.IMAGE_NAME[name], version[0]) if name in ci.IMAGE_NAME and version else None


def _dockerfile(text: str):
    for ref in re.findall(r"(?im)^[ \t]*FROM[ \t]+(?:--\S+[ \t]+)*(\S+)", text):
        if found := image_claim(ref):
            yield *found, PIN


def _without_comments(xml: str) -> str:
    head, *rest = xml.split("<!--")
    return head + "".join(part.partition("-->")[2] for part in rest)


def _pom(text: str):
    if "<!DOCTYPE" in text or "<!ENTITY" in text:  # no real pom has one
        return
    for _, v in _POM.findall(_without_comments(text)):
        yield "java", v, LEVEL


def _gradle(text: str):
    text = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("//"))
    for pattern in _GRADLE:
        for v in pattern.findall(text):
            yield "java", v.replace("_", ".").rstrip("."), LEVEL


def _json_at(text: str, *keys: str) -> str | None:
    node = json.loads(text)
    for key in keys:
        node = node.get(key) if isinstance(node, dict) else None
    return node if isinstance(node, str) else None


def _composer(text: str):
    if v := _json_at(text, "require", "php"):
        yield "php", re.sub(r"@\w+", "", v), RANGE


def _package_json(text: str):
    if v := _json_at(text, "engines", "node"):
        yield "node", v, RANGE


def _python_requires(text: str):
    for v in re.findall(r"(?m)\bpython_requires[ \t]*=[ \t]*[\"']?([<>=!~^0-9][<>=!~0-9.*, ]{0,50})", text):
        yield "python", v.strip(), RANGE


def _setup_py(text: str):
    yield from _one_of("python", re.findall(r"Programming Language :: Python :: (\d(?:\.\d{1,2})?)(?![\d.])", text))
    yield from _python_requires(text)


def _pyproject(text: str):
    project = tomllib.loads(text).get("project")
    v = project.get("requires-python") if isinstance(project, dict) else None
    if isinstance(v, str):
        yield "python", v, RANGE


def _tox(text: str):
    """The `py27` and `py{36,39}` names of the environments."""
    block = re.search(r"(?m)^env_?list[ \t]*=(.*(?:\n[ \t]+.*)*)", text)
    if not block:
        return
    names = re.sub(r"py\{([\d,. ]{1,80})\}", lambda m: " ".join("py" + n.strip() for n in m[1].split(",")), block[1])
    for digits in re.findall(r"(?<![\w.])py(\d\.?\d{0,2})(?!\d)", names):
        d = digits.replace(".", "")
        yield "python", d if len(d) == 1 else f"{d[0]}.{d[1:]}", PIN


def _gemfile(text: str):
    for line in re.findall(r"(?m)^[ \t]*ruby[ \t(]+([\"'].*)", text):
        parts = re.findall(r"[\"']([<>=~]{0,2} ?\d[\d.]{0,20})[\"']", line.split("#")[0])
        if parts:
            exact = len(parts) == 1 and parts[0][0].isdigit()
            yield "ruby", ", ".join(parts), PIN if exact else RANGE


def _go_mod(text: str):
    if m := re.search(r"(?m)^go[ \t]+(\d{1,3}\.\d{1,3})", text):
        yield "go", f">={m[1]}", RANGE


_FILES = [
    *[(n, VERSION_FILE, lambda text, n=n: _version_file(n, text))
      for n in (".python-version", ".ruby-version", ".nvmrc", ".java-version", ".tool-versions")],
    ("Dockerfile", DOCKERFILE, _dockerfile),
    ("pom.xml", BUILD_FILE, _pom), ("build.gradle", BUILD_FILE, _gradle), ("build.gradle.kts", BUILD_FILE, _gradle),
    ("composer.json", BUILD_FILE, _composer), ("package.json", BUILD_FILE, _package_json),
    ("setup.py", BUILD_FILE, _setup_py), ("setup.cfg", BUILD_FILE, _python_requires),
    ("pyproject.toml", BUILD_FILE, _pyproject), ("tox.ini", BUILD_FILE, _tox),
    ("Gemfile", BUILD_FILE, _gemfile), ("go.mod", BUILD_FILE, _go_mod),
]


def _first(found: list[Claim]) -> list[Claim]:
    return list(dict.fromkeys(found))[:MAX_CLAIMS]


def _ci_claims(repo: Path) -> list[Claim]:
    out = []
    for path in ci.version_files(repo):
        if read(repo, path) is None:
            continue
        try:
            pairs, images = ci.versions(path)
        except Exception:  # noqa: BLE001 - a broken file never stops setup
            continue
        pairs += [c for c in map(image_claim, images) if c]
        source = path.relative_to(repo).as_posix()
        out += _first([Claim(lang, _jdk_name(v) if lang == "java" else v, PIN, CI_FILE, source) for lang, v in pairs])
    return out


def claims(repo: Path) -> list[Claim]:
    """Everything the files say, the most trusted first."""
    out = []
    for name, trust, reader in _FILES:
        text = read(repo, repo / name)
        if text is None:
            continue
        try:
            out += _first([Claim(lang, value, kind, trust, name) for lang, value, kind in reader(text)])
        except Exception:  # noqa: BLE001 - a broken file never stops setup
            continue
    try:
        out += _ci_claims(repo)
    except OSError:
        pass
    return sorted(out, key=lambda c: c.trust)
