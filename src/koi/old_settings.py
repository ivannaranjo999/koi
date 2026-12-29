"""What koi leaves of a removed feature (Telegram, T-605): project files of older versions may still hold it.

The one place that knows the old names. Loading ignores the section; `koi doctor` names the file that has it."""

from __future__ import annotations

import os
from pathlib import Path

import yaml

SECTION = "telegram"
# Its token may still stand in a .env file. koi loads those whole, so the variable is dropped again: it is a
# credential, and no agent or command koi starts may get it.
SECRET = "TELEGRAM_BOT_TOKEN"


def forget_secret() -> None:
    os.environ.pop(SECRET, None)


def files_with_section(project_file: Path, global_file: Path) -> list[Path]:
    """The files that still have the section: the project's own, and `defaults:` of koi.yaml."""
    found = []
    for path, key in ((project_file, None), (global_file, "defaults")):
        try:
            raw = yaml.safe_load(path.read_text()) or {}
            if SECTION in ((raw.get(key) or {}) if key else raw):
                found.append(path)
        except (OSError, ValueError, TypeError, AttributeError, yaml.YAMLError):
            continue  # a file koi cannot read is another check's business
    return found
