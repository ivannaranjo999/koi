import importlib.metadata
import importlib.util
import shutil
import tomllib
from pathlib import Path

import koi
from koi import release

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


def test_dashboard_and_server_use_the_same_version():
    from koi.web import server
    assert server.__version__ == koi.__version__
