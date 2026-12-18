"""koi: a self-hosted software team of Claude Code agents."""

from pathlib import Path


def _read_version() -> str:
    """Version from pyproject.toml of a source checkout (always current after a release
    bump, unlike editable-install metadata), else installed metadata, else a placeholder."""
    try:
        import tomllib
        pyproject = Path(__file__).resolve().parents[2] / "pyproject.toml"
        if pyproject.is_file():
            project = tomllib.loads(pyproject.read_text(encoding="utf-8")).get("project", {})
            if project.get("name") == "koi-factory" and project.get("version"):
                return str(project["version"])
    except Exception:
        pass
    try:
        from importlib import metadata
        return metadata.version("koi-factory")
    except Exception:
        return "0+unknown"


__version__ = _read_version()
