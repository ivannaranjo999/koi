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
