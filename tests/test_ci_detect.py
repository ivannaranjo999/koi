from __future__ import annotations

from koi import doctor
from koi.ci import detect_ci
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


def test_fallbacks_and_empty(tmp_path):
    assert detect_ci(tmp_path).found is False and detect_ci(tmp_path).test == []
    (tmp_path / "go.mod").write_text("module x\n")
    i = detect_ci(tmp_path)
    assert not i.found and i.test == ["go test ./..."] and "go.mod" in i.source


def test_malformed_yaml(tmp_path):
    wf(tmp_path, "jobs: [unclosed\n  - : :")
    i = detect_ci(tmp_path)
    assert not i.found


def test_detected_check_command(tmp_path):
    wf(tmp_path, "jobs:\n  t:\n    steps:\n      - run: pytest -q\n")
    d = detect(tmp_path)
    assert d.check_command == "koi ci-check" and "ci.yml" in d.check_source
    (tmp_path / ".github" / "workflows" / "ci.yml").unlink()
    (tmp_path / "Makefile").write_text("test:\n\techo\n")
    d = detect(tmp_path)
    assert d.check_command == "make test"


def test_doctor_check_ci(repo, tmp_path, monkeypatch):
    from koi.config import Config
    wf(repo, "jobs:\n  t:\n    strategy:\n      matrix:\n        python-version: ['3.99']\n    steps:\n      - run: pytest -q\n")
    monkeypatch.setattr("shutil.which", lambda n: None)
    monkeypatch.setattr(doctor, "smoke_check_command", lambda cfg, runner=None: (False, "cannot start: no docker"))
    cfg = Config(name="p", repo=repo, dir=tmp_path)
    cfg.runner.kind = "local"  # the host's pythons count only with the local runner
    cs = {c.name: c for c in doctor.check_ci(cfg)}
    assert "koi ci-check" in cs["check command"].detail
    assert not cs["check command"].ok and "no docker" in cs["check command"].detail
    assert "3.99" in cs["ci python"].detail
    assert not cs["ci python installed"].ok and not cs["ci python installed"].required
    cfg.runner.kind = "docker"  # docker runner: asked inside the agent image instead (docker down: no check)
    monkeypatch.setattr(doctor, "_ci_runtimes_in_image", lambda c, n, v: [doctor.Check("ci python installed", True, "x")])
    assert {c.name: c for c in doctor.check_ci(cfg)}["ci python installed"].ok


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
