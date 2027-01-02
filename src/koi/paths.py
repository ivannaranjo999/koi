"""Every path koi uses on this machine. The only module that reads KOI_HOME or builds paths from ~/.koi.

Layout (KOI_HOME, default ~/.koi):

    config/koi.yaml               machine-wide settings
    config/skills/<name>/         user-added skills (SKILL.md + files)
    config/secrets.env            shared secrets (mode 600)
    config/projects/<n>.yaml      per-project settings
    config/projects/.checked      projects whose file was cleaned of removed settings
    config/projects/<n>.env       per-project secrets, override secrets.env (mode 600)
    projects/<n>/board/           tickets, project-summary.md, handoffs/ (human-readable)
    projects/<n>/brain/           project brain (reserved)
    projects/<n>/roles/          role prompt overrides and custom roles (`koi set role`)
    state/koi.db, state.json, devices.json, logins.json, koi.pid, install.json, requests/, logs/koi.log, config-backups/,
        backups/
    state/projects/<n>/koi.db, runs/, deploys/
    removed/<n>/<time>/           data of projects taken out with `koi delete project`
    kai/                          kAI's home (mode 700): brief, Claude Code settings and chats (`koi.kai`)

Standard library only.
"""

from __future__ import annotations

import os
from pathlib import Path

DB_NAME = "koi.db"
PID_NAME = "koi.pid"
RELEASE_LOCK_NAME = "release.lock"


def home() -> Path:
    """KOI_HOME, else ~/.koi."""
    return Path(os.environ.get("KOI_HOME") or (Path.home() / ".koi")).expanduser()


# ------------------------------------------------------------------ config/
def config_dir() -> Path:
    return home() / "config"


def global_config() -> Path:
    return config_dir() / "koi.yaml"


def secrets_env() -> Path:
    return config_dir() / "secrets.env"


def projects_config_dir() -> Path:
    return config_dir() / "projects"


def checked_projects_file() -> Path:
    """The projects whose config file lost its removed settings (`koi.removed_settings`), one name per line."""
    return projects_config_dir() / ".checked"


def project_config(name: str) -> Path:
    return projects_config_dir() / f"{name}.yaml"


def skills_dir() -> Path:
    """User-added skills: config/skills/<name>/SKILL.md."""
    return config_dir() / "skills"


def project_env(name: str) -> Path:
    return projects_config_dir() / f"{name}.env"


def kai_home() -> Path:
    """HOME of the kAI assistant: its brief, Claude Code settings and chat history."""
    return home() / "kai"


def kai_empty_file() -> Path:
    """The empty file mounted over every secret file in kAI's container."""
    return state_dir() / "kai-empty"


def kai_empty_dir() -> Path:
    """The empty folder mounted over backups_dir() in kAI's container."""
    return state_dir() / "kai-empty-dir"


def kai_status_json() -> Path:
    """Progress of the last kAI start the dashboard asked for (`koi.kai.requests`)."""
    return state_dir() / "kai.json"


def backup_archives_glob() -> str:
    """Name pattern, inside state_dir(), of archives an earlier koi left there: they hold .env files, so kAI must not see them."""
    return "backup-*.tar.gz"


# ---------------------------------------------------------------- projects/
def projects_dir() -> Path:
    return home() / "projects"


def project_dir(name: str) -> Path:
    """The human work dir of a project (board, brain, role overrides)."""
    return projects_dir() / name


def board_dir(name: str) -> Path:
    return project_dir(name) / "board"


def project_roles_dir(name: str) -> Path:
    """Per-project role prompt overrides and custom roles: projects/<n>/roles/<role>.md."""
    return project_dir(name) / "roles"


def house_rules(name: str) -> Path:
    """The project's house rules, one `- name: text` per line (`koi.house_rules`)."""
    return project_dir(name) / "house-rules.md"


# ----------------------------------------------------------------- removed/
def removed_dir() -> Path:
    """The kept data of deleted projects: removed/<n>/<time>/ (`koi.project_removal`), mode 700: it holds .env files.
    kAI's container never sees it."""
    return home() / "removed"


# ------------------------------------------------------------------- state/
def project_image_file(name: str) -> Path:
    """The Dockerfile of the project's own agent image (`koi.project_image`); its folder is the build context."""
    return project_dir(name) / "agent-image" / "Dockerfile"


def state_dir() -> Path:
    return home() / "state"


def global_db() -> Path:
    return state_dir() / DB_NAME


def devices_file() -> Path:
    """Paired web devices (hashed tokens, mode 600). Only devices.py reads or writes it."""
    return state_dir() / "devices.json"


def logins_file() -> Path:
    """Paired phones that ask to sign in again (mode 600). Only relogin.py reads or writes it."""
    return state_dir() / "logins.json"


def state_json() -> Path:
    return state_dir() / "state.json"


def pid_file() -> Path:
    return state_dir() / PID_NAME


def install_json(base: Path | None = None) -> Path:
    """install.json under `base` (a KOI_HOME) or the current home."""
    return (base or home()) / "state" / "install.json"


def config_backups_dir() -> Path:
    """Copies of config files taken before koi changes them (newest 20 per file)."""
    return state_dir() / "config-backups"


def backups_dir() -> Path:
    """Daily archives of settings, boards and brains (`koi.home_backup`), mode 700. kAI's container never sees it."""
    return state_dir() / "backups"


def is_secret_backup(name: str) -> bool:
    """Is this the name of an archive in backups_dir() that holds .env files (`backup_secrets`)?"""
    return name.startswith("koi-") and name.endswith("-secrets.tar.gz")


def is_env_copy(name: str) -> bool:
    """`x.env` and what editors and people leave next to it (`x.env~`, `.x.env.swp`, `x.env.bak`): holds secrets."""
    return ".env" in name and ".yaml" not in name  # a project may be called `my.env`


def requests_dir() -> Path:
    return state_dir() / "requests"


def log_file() -> Path:
    return state_dir() / "logs" / "koi.log"


def venv_dir(base: Path | None = None) -> Path:
    """The fallback venv install.sh creates when neither uv nor pipx is available."""
    return (base or home()) / "venv"


def project_state_dir(name: str) -> Path:
    return state_dir() / "projects" / name


def proofs_dir(name: str) -> Path:
    return project_state_dir(name) / "proofs"


def deploys_dir(name: str) -> Path:
    """Output and exit codes of the project's deploys: deploys/<env>/<time>/ (`koi.deploys`), mode 700."""
    return project_state_dir(name) / "deploys"


def remote_data_dir(name: str) -> Path:
    """Fetched copies of `data.remote`: remote-data/<source>/{current,new,run}/ (`koi.remote_data`), mode 700."""
    return project_state_dir(name) / "remote-data"


def package_cache_dir(name: str) -> Path:
    """pip and npm downloads the agent runs of the project share. Only package_cache.py uses it."""
    return project_state_dir(name) / "package-cache"


def runs_dir(name: str) -> Path:
    return project_state_dir(name) / "runs"


def project_db(name: str) -> Path:
    return project_state_dir(name) / DB_NAME


# ------------------------------------------------------------------ helpers
def image_need_json(name: str) -> Path:
    """Which language versions the project's agent image lacks, as last looked up. Only image_need.py uses it."""
    return project_state_dir(name) / "image-need.json"


def ensure_secret_file(path: Path, text: str = "") -> Path:
    """Create `path` with `text` if missing (parents too) and make it mode 600 either way."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(text)
    path.chmod(0o600)
    return path


def tool_updates_json() -> Path:
    """Last update of the agent CLIs per agent image (machine-wide: projects share images). Only tool_update.py uses it."""
    return state_dir() / "tool-updates.json"


def runner_gate_json() -> Path:
    """Machine-wide Docker health gate (closed while containers cannot start). Only runner_health.py uses it."""
    return state_dir() / "runner-gate.json"
