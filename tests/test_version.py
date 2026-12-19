import importlib.metadata
import importlib.util
import shutil
import tomllib
from pathlib import Path

import koi
from koi import release
from test_supervisor_web import home, web  # noqa: F401  (fixtures)

ROOT = Path(koi.__file__).resolve().parents[2]


def _load(init: Path):
    spec = importlib.util.spec_from_file_location("koi_copy_version", init)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_version_equals_pyproject():
    want = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    assert koi.__version__ == want


def test_release_bump_changes_what_the_package_reports(tmp_path):
    (tmp_path / "src" / "koi").mkdir(parents=True)
    shutil.copy(ROOT / "src/koi/__init__.py", tmp_path / "src/koi/__init__.py")
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "koi-factory"\nversion = "0.0.1"\n')
    assert _load(tmp_path / "src/koi/__init__.py").__version__ == "0.0.1"
    release.bump_files(tmp_path, "9.9.9")
    assert _load(tmp_path / "src/koi/__init__.py").__version__ == "9.9.9"


def test_foreign_pyproject_is_ignored_and_import_never_fails(tmp_path, monkeypatch):
    (tmp_path / "src" / "koi").mkdir(parents=True)
    shutil.copy(ROOT / "src/koi/__init__.py", tmp_path / "src/koi/__init__.py")
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "other"\nversion = "1.2.3"\n')

    def missing(name):
        raise importlib.metadata.PackageNotFoundError(name)
    monkeypatch.setattr(importlib.metadata, "version", missing)
    assert _load(tmp_path / "src/koi/__init__.py").__version__ == "0+unknown"


def test_dashboard_api_and_cli_report_the_same_version(web, capsys):
    import json
    from koi import cli
    from koi.web import server
    from test_supervisor_web import call
    status, text = call(web + "/api/overview")
    assert status == 200
    assert json.loads(text)["version"] == koi.__version__
    assert server.overview()["version"] == koi.__version__
    try:
        cli.main(["--version"])
    except SystemExit:
        pass
    assert koi.__version__ in capsys.readouterr().out


def test_version_file_is_the_last_fallback(tmp_path, monkeypatch):
    (tmp_path / "koi").mkdir()
    shutil.copy(ROOT / "src/koi/__init__.py", tmp_path / "koi/__init__.py")

    def missing(name):
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(importlib.metadata, "version", missing)
    assert _load(tmp_path / "koi/__init__.py").__version__ == "0+unknown"
    (tmp_path / "koi/_version.txt").write_text("4.5.6\n")
    assert _load(tmp_path / "koi/__init__.py").__version__ == "4.5.6"


def test_dashboard_build_writes_version_and_hash_tracks_it(monkeypatch):
    from koi import dashboard
    seen = {}

    def fake_run(argv, **kw):
        ctx = Path(argv[-1])
        seen["v"] = (ctx / "koi" / "_version.txt").read_text()
        return __import__("subprocess").CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(dashboard.subprocess, "run", fake_run)
    dashboard.build("img")
    assert seen["v"] == koi.__version__
    before = dashboard.code_hash()
    assert dashboard.code_hash() == before
    monkeypatch.setattr(dashboard, "__version__", "99.0.0")
    assert dashboard.code_hash() != before
