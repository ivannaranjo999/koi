"""koi: a self-hosted software team of AI coding agents (Claude Code, Codex, ...)."""

from pathlib import Path


def _read_version() -> str:
    """Version from pyproject.toml of a source checkout (always current after a release
    bump, unlike editable-install metadata), else installed metadata, else `_version.txt` next to
    the package (written into the koi-dash image, which has neither), else a placeholder."""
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
        pass
    try:
        text = (Path(__file__).resolve().parent / "_version.txt").read_text(encoding="utf-8").strip()
        if text:
            return text
    except Exception:
        pass
    return "0+unknown"


__version__ = _read_version()
