from __future__ import annotations

from koi import doctor
from koi.ci import detect_ci, versions
from koi.detect import detect


def wf(repo, text, name="ci.yml"):
    d = repo / ".github" / "workflows"
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(text)


def test_python_matrix(tmp_path):
    wf(tmp_path, """
jobs:
  t:
    strategy:
      matrix:
        python-version: ["3.11", "3.13"]
    steps:
      - uses: actions/setup-python@v5
        with: {python-version: "${{ matrix.python-version }}"}
      - run: pip install -e '.[dev]'
      - run: ruff check .
      - run: |
          pytest -q
""")
    i = detect_ci(tmp_path)
    assert i.found and i.runtimes == {"python": ["3.11", "3.13"]}
    assert i.test == ["pytest -q"] and i.install == ["pip install -e '.[dev]'"]
    assert ".github/workflows/ci.yml" in i.source


def test_node(tmp_path):
    wf(tmp_path, """
jobs:
  t:
    steps:
      - uses: actions/setup-node@v4
        with: {node-version: 20}
      - run: npm ci && npm test
""")
    i = detect_ci(tmp_path)
    assert i.found and i.test == ["npm test"] and i.install == ["npm ci"] and i.runtimes == {"node": ["20"]}


def test_gitlab(tmp_path):
    (tmp_path / ".gitlab-ci.yml").write_text("image: python:3.12\ntest:\n  script:\n    - pip install .\n    - pytest\n")
    i = detect_ci(tmp_path)
    assert i.found and i.test == ["pytest"] and i.runtimes == {"python": ["3.12"]}


def test_only_the_runtimes_ci_check_can_install(tmp_path):
    """`versions` shares the reading and knows more languages; `detect_ci` stays with Python, Node and Go."""
    wf(tmp_path, """
jobs:
  t:
    strategy:
      matrix: {java: [8], go-version: ["1.21"]}
    steps:
      - uses: actions/setup-java@v4
        with: {java-version: 17}
      - run: make test
""")
    assert detect_ci(tmp_path).runtimes == {"go": ["1.21"]}
    assert versions(tmp_path / ".github/workflows/ci.yml") == [("go", "1.21"), ("java", "8"), ("java", "17")]
    lab = tmp_path / "lab"
    lab.mkdir()
    (lab / ".gitlab-ci.yml").write_text(
        "image: {name: 'node:20-alpine'}\na: {image: 'php:5.6', script: [make test]}\n"
        "b: {image: 'maven:3-jdk-8'}\nc: {image: 'docker.io/library/python:3.12'}\nd: {image: [1]}\n")
    assert detect_ci(lab).runtimes == {"node": ["20"]}
    assert versions(lab / ".gitlab-ci.yml") == [("node", "20"), ("php", "5.6"), ("java", "8"), ("python", "3.12")]


def test_fallbacks_and_empty(tmp_path):
    assert detect_ci(tmp_path).found is False and detect_ci(tmp_path).test == []
    (tmp_path / "go.mod").write_text("module x\n")
    i = detect_ci(tmp_path)
    assert not i.found and i.test == ["go test ./..."] and "go.mod" in i.source


def test_malformed_yaml(tmp_path):
    wf(tmp_path, "jobs: [unclosed\n  - : :")
    i = detect_ci(tmp_path)
    assert not i.found


def test_doctor_check_ci(repo, tmp_path, monkeypatch):
    from koi.config import Config
    wf(repo, "jobs:\n  t:\n    strategy:\n      matrix:\n        python-version: ['3.99']\n    steps:\n      - run: pytest -q\n")
    monkeypatch.setattr("shutil.which", lambda n: None)
    cfg = Config(name="p", repo=repo, dir=tmp_path)
    cfg.runner.kind = "local"  # the host's pythons count only with the local runner
    cs = {c.name: c for c in doctor.check_ci(cfg)}
    assert "check command" not in cs
    assert "3.99" in cs["ci python"].detail
    assert not cs["ci python installed"].ok and not cs["ci python installed"].required
    cfg.runner.kind = "docker"  # docker runner: compared with the agent image instead
    cs = {c.name: c for c in doctor.check_ci(cfg)}
    assert "ci python installed" not in cs
    assert cs["language versions"].detail.startswith("needs Python 3.99 (.github/workflows/")


def test_install_of_test_tool_is_not_a_test(tmp_path):
    wf(tmp_path, """
jobs:
  t:
    steps:
      - run: pip install pytest
      - run: pip install tox
      - run: pytest -q
""")
    i = detect_ci(tmp_path)
    assert i.test == ["pytest -q"]
    assert "pip install pytest" in i.install


def test_yarn_test_is_test_not_install(tmp_path):
    wf(tmp_path, "jobs:\n  t:\n    steps:\n      - run: yarn\n      - run: yarn install --frozen-lockfile\n      - run: yarn test\n")
    i = detect_ci(tmp_path)
    assert i.found and i.test == ["yarn test"]
    assert i.install == ["yarn", "yarn install --frozen-lockfile"]


def test_fallback_keeps_install_and_labels_ci_file(tmp_path):
    wf(tmp_path, "jobs:\n  t:\n    steps:\n      - run: pip install -e .\n      - run: nox -s tests\n")
    (tmp_path / "go.mod").write_text("module x\n")
    i = detect_ci(tmp_path)
    assert not i.found and i.install == ["pip install -e ."]
    assert "(no CI file)" not in i.source


def test_unquoted_versions_stay_strings(tmp_path):
    wf(tmp_path, """
jobs:
  t:
    strategy:
      matrix:
        python-version: [3.10, 3.12]
        node-version: [18, 20]
    steps:
      - uses: actions/setup-go@v5
        with:
          go-version: 1.20
      - run: pytest
""")
    i = detect_ci(tmp_path)
    assert i.runtimes == {"python": ["3.10", "3.12"], "node": ["18", "20"], "go": ["1.20"]}


def test_global_safe_loader_untouched():
    import yaml

    import koi.ci  # noqa: F401

    assert yaml.safe_load("v: 3.10")["v"] == 3.1
    assert yaml.safe_load("v: 1")["v"] == 1
