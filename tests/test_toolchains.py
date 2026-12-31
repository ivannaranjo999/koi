import json
import subprocess

import pytest

from koi import toolchain_image, toolchain_spec, toolchains
from koi.config import Config
from koi.kai import setup

OUTPUT = ("python\tPython 3.11.2 \npython\tPython 3.11.2 \n"
          'java\topenjdk version "17.0.9" 2023-10-17 \nnode\tv22.1.0 \n')


def put(repo, files):
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return repo


def labels(repo, files):
    return [n.label() for n in toolchains.needs(put(repo, files))]


def docker(output=OUTPUT, code=0, calls=None):
    def run(args, **kw):
        if calls is not None:
            calls.append(args)
        if args[1] == "image":
            return subprocess.CompletedProcess(args, code, "sha256:abc\n", "")
        return subprocess.CompletedProcess(args, 0, output, "")
    return run


POM = """<project><properties><maven.compiler.source>1.6</maven.compiler.source>
<!-- <java.version>21</java.version> --><maven.compiler.target>1.6</maven.compiler.target></properties></project>"""
SETUP_PY = """setup(classifiers=["Programming Language :: Python :: 2",
  "Programming Language :: Python :: 2.7"])"""


@pytest.mark.parametrize("files, expected", [
    ({"pom.xml": POM}, ["Java 6 (pom.xml)"]),
    ({"composer.json": json.dumps({"require": {"php": ">=5.3"}})}, ["PHP >=5.3 (composer.json)"]),
    ({"composer.json": json.dumps({"require": {"php": "^5.6"}})}, ["PHP ^5.6 (composer.json)"]),
    ({"setup.py": SETUP_PY}, ["Python 2.7 (setup.py)"]),
    ({"tox.ini": "[tox]\nenvlist = py27,\n    py{36,39}-django\n"},
     ["Python 2.7 (tox.ini)", "Python 3.6 (tox.ini)", "Python 3.9 (tox.ini)"]),
    ({"pom.xml": POM, ".travis.yml": "language: python\npython:\n  - 2.7\n"},
     ["Java 6 (pom.xml)", "Python 2.7 (.travis.yml)"]),
    ({".travis.yml": "jdk: openjdk8\nphp: [5.3]\nmatrix:\n  include:\n    - node_js: 8\n"},
     ["Java 8 (.travis.yml)", "PHP 5.3 (.travis.yml)", "Node 8 (.travis.yml)"]),
    ({".tool-versions": "nodejs 18.17.0 # lts\njava temurin-17.0.2+8\nruby 2.5.1\n"},
     ["Java 17 (.tool-versions)", "Node 18 (.tool-versions)", "Ruby 2.5 (.tool-versions)"]),
    ({".nvmrc": "v16.3.0\n", ".java-version": "1.8\n", ".ruby-version": "ruby-2.6.3\n"},
     ["Java 8 (.java-version)", "Node 16 (.nvmrc)", "Ruby 2.6 (.ruby-version)"]),
    ({"Dockerfile": "FROM --platform=linux/amd64 php:5.6-apache\nFROM maven:3.8-openjdk-11 AS build\n"},
     ["Java 11 (Dockerfile)", "PHP 5.6 (Dockerfile)"]),
    ({".gitlab-ci.yml": "test:\n  image: ruby:2.7\n  script: [rake]\n"}, ["Ruby 2.7 (.gitlab-ci.yml)"]),
    ({".github/workflows/t.yml": "jobs:\n  t:\n    steps:\n      - uses: actions/setup-java@v4\n"
      "        with: {java-version: 7}\n      - uses: shivammathur/setup-php@v2\n        with: {php-version: '7.4'}\n"},
     ["Java 7 (.github/workflows/t.yml)", "PHP 7.4 (.github/workflows/t.yml)"]),
    ({"build.gradle": "sourceCompatibility = JavaVersion.VERSION_1_7\n"}, ["Java 7 (build.gradle)"]),
    ({"package.json": '{"engines": {"node": ">=14 <17"}}'}, ["Node >=14 <17 (package.json)"]),
    ({"Gemfile": "source 'x'\nruby '~> 2.5'\n", "go.mod": "module x\n\ngo 1.21\n"},
     ["Ruby ~> 2.5 (Gemfile)", "Go >=1.21 (go.mod)"]),
])
def test_needs(tmp_path, files, expected):
    assert labels(tmp_path, files) == expected


def test_the_more_trusted_source_wins_and_both_are_named(tmp_path):
    assert labels(tmp_path, {".python-version": "2.7.18\n", "setup.py": "setup(python_requires='>=3.8')"}) == [
        "Python 2.7 (.python-version; setup.py says >=3.8)"]


def test_a_source_that_agrees_is_not_named(tmp_path):
    assert labels(tmp_path, {".python-version": "3.11.4\n", "pyproject.toml": '[project]\nrequires-python=">=3.8"\n',
                             "setup.py": '"Programming Language :: Python :: 3"'}) == ["Python 3.11 (.python-version)"]


@pytest.mark.parametrize("files", [
    {"pom.xml": '<!DOCTYPE p [<!ENTITY a "6">]><source>1.6</source>'},
    {"pom.xml": "<source>1.6</source>" + " " * 300_000},
    {"pom.xml": "<!--" * 50_000},
    {"composer.json": "{" * 100_000},
    {"composer.json": '{"require": {"php": "; rm -rf /"}}', "package.json": '["engines"]'},
    {"pyproject.toml": "[[[", ".python-version": "my-venv\n", ".nvmrc": "lts/*\n", "Dockerfile": "FROM scratch\n"},
    {".travis.yml": "a: &a [1,1,1,1,1,1,1,1,1]\nb: &b [*a,*a,*a,*a,*a,*a,*a,*a]\npython: [*b,*b,*b,*b,*b]\n"},
    {".github/workflows/t.yml": "jobs: [unclosed\n - : :"},
    {".gitlab-ci.yml": "[" * 5000},
])
def test_broken_huge_and_hostile_files_give_nothing(tmp_path, files):
    assert toolchains.needs(put(tmp_path, files)) == []


def test_one_file_gives_a_limited_number_of_versions(tmp_path):
    names = ",".join(f"py2{n}" for n in range(10, 100))
    assert len(toolchains.needs(put(tmp_path, {"tox.ini": f"[tox]\nenvlist = {names}\n"}))) == 50
    lines = "".join(f"2.{n}\n" for n in range(20_000))
    [need] = toolchains.needs(put(tmp_path / "list", {".python-version": lines}))
    assert need.wanted.endswith("2.48 or 2.49")


CLASSIFIERS = "".join(f'"Programming Language :: Python :: {v}",\n' for v in ("3", "3.8", "3.9", "3.10", "3.11"))


@pytest.mark.parametrize("files, wanted", [
    ({"setup.py": CLASSIFIERS}, "3.8, 3.9, 3.10 or 3.11"),
    ({".python-version": "3.11.4\n2.7.18\n"}, "3.11 or 2.7"),
    ({".tool-versions": "python 3.11.4 2.7.18 system\n"}, "3.11 or 2.7"),
])
def test_one_of_a_list_is_enough(tmp_path, files, wanted):
    [need] = toolchains.needs(put(tmp_path, files))
    assert need.wanted == wanted
    assert toolchains.missing([need], "img", docker()) == []
    toolchain_image._CACHE.clear()
    assert toolchains.missing([need], "img", docker("python\tPython 3.6.1\n")) == [need]


def test_a_list_is_named_when_a_more_trusted_file_differs(tmp_path):
    assert labels(tmp_path, {".python-version": "2.7\n", "setup.py": CLASSIFIERS}) == [
        "Python 2.7 (.python-version; setup.py says 3.8, 3.9, 3.10 or 3.11)"]
    assert labels(tmp_path / "range", {".python-version": "2.7\n3.6\n", "setup.py": "python_requires='>=3.8'"}) == [
        "Python 2.7 or 3.6 (.python-version; setup.py says >=3.8)"]


def test_a_link_out_of_the_repository_is_not_read(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (tmp_path / "outside").write_text("2.7")
    (repo / ".python-version").symlink_to(tmp_path / "outside")
    assert toolchains.needs(repo) == []


def test_missing_asks_the_image_once(tmp_path):
    found = toolchains.needs(put(tmp_path, {"pom.xml": POM, ".travis.yml": "python: ['2.7', '3.11']\n"}))
    calls = []
    lacking = toolchains.missing(found, "img", docker(calls=calls))
    assert [n.wanted for n in lacking] == ["6", "2.7"]  # JDK 17 no longer builds Java 6
    assert [n.language for n in toolchains.missing(found, "img", docker(calls=calls))] == ["java", "python"]
    assert [a[1] for a in calls] == ["image", "run", "image"]
    toolchain_image._CACHE.clear()
    assert [n.wanted for n in toolchains.missing(found, "img", docker(""))] == ["6", "2.7", "3.11"]


@pytest.mark.parametrize("language, text, installed, ok", [
    ("php", ">=5.3", (8, 2, 1), True), ("php", "^5.6", (8, 2), False), ("php", "~7.1", (7, 4), True),
    ("php", "^7.2 || ^8.0", (8, 1), True), ("php", "5.*", (5, 6, 40), True), ("node", "~18.1", (18, 2), False),
    ("node", "18.x", (18, 20), True), ("node", "14 - 16", (16, 4), True), ("python", ">=2.7, <3", (3, 11), False),
])
def test_constraints(language, text, installed, ok):
    assert toolchain_spec.allows(toolchain_spec.constraint(language, text), installed) is ok


def report(tmp_path, monkeypatch, files, run):
    monkeypatch.setattr(toolchain_image.subprocess, "run", run)
    monkeypatch.setattr(toolchain_image, "installed", INSTALLED)
    return toolchains.report(put(tmp_path, files), "docker", "img")


INSTALLED = toolchain_image.installed  # before the autouse fixture takes Docker away


def test_report_sentences(tmp_path, monkeypatch):
    both = {"pom.xml": POM, ".travis.yml": "python: ['2.7']\n"}
    found = report(tmp_path, monkeypatch, both, docker("node\tv22.1.0\n"))
    assert found.sentence == "needs Java 6 (pom.xml) and Python 2.7 (.travis.yml); the agent image has neither"
    assert "koi run image --for-project" in found.hint and not found.ok


def test_nothing_to_say_when_the_image_has_it(tmp_path, monkeypatch):
    files = {".python-version": "3.11\n", "package.json": '{"engines": {"node": ">=18"}}'}
    assert report(tmp_path, monkeypatch, files, docker()) is None


def test_uv_brings_newer_pythons(tmp_path, monkeypatch):
    files = {".travis.yml": "python: ['3.9', '3.13']\n"}
    assert report(tmp_path, monkeypatch, files, docker("uv\tuv 0.5.0\n")) is None


def test_not_checked_without_the_image(tmp_path, monkeypatch):
    found = report(tmp_path, monkeypatch, {"pom.xml": POM}, docker(code=1))
    assert found.sentence == "needs Java 6 (pom.xml); not checked: Docker or the agent image is not available"


def test_local_runner_and_a_project_without_versions(tmp_path):
    assert toolchains.report(tmp_path, "docker", "img") is None
    found = toolchains.report(put(tmp_path, {"pom.xml": POM}), "local", "img")
    assert found.ok and "not checked: agents run on this machine" in found.sentence


def test_doctor_row_and_kai_fact(tmp_path):
    from koi import doctor

    put(tmp_path, {"pom.xml": POM})
    row = {c.name: c for c in doctor.check_ci(Config(name="p", repo=tmp_path, dir=tmp_path))}["language versions"]
    assert row.detail.startswith("needs Java 6 (pom.xml)") and not row.required
    text = setup.opening_prompt("p", tmp_path, versions=row.detail)
    assert f"the project {row.detail}." in text
