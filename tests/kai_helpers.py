"""A KOI_HOME with two projects and every kind of secret file, for the kAI container tests."""
from __future__ import annotations

from pathlib import Path

SECRET = "sk-very-secret"


def write(path: Path, text: str = f"TOKEN={SECRET}\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def add_project(home: Path, name: str, repo: Path) -> Path:
    write(home / "config/projects" / f"{name}.yaml", f"project:\n  name: {name}\n  repo: {repo}\n")
    return write(home / "config/projects" / f"{name}.env")


def make_home(base: Path) -> Path:
    """base/koi (KOI_HOME) with projects a (base/code/a, has .env files) and b (base/code/b)."""
    home = base / "koi"
    write(home / "config/koi.yaml", "kai:\n  model: opus\n")
    write(home / "config/secrets.env", f"CLAUDE_CODE_OAUTH_TOKEN={SECRET}\nANTHROPIC_API_KEY={SECRET}-api\n")
    write(home / "state/backup-20260101.tar.gz")
    write(home / "state/config-backups/20260101T000000Z-a.env")
    write(home / "state/config-backups/20260101T000000Z-a.yaml", "x: 1\n")
    for name in ("a", "b"):
        (base / "code" / name).mkdir(parents=True)
        add_project(home, name, base / "code" / name)
    for name in (".env", ".env.local", ".env.example", ".env.sample", ".env.template"):
        write(base / "code/a" / name)
    return home
