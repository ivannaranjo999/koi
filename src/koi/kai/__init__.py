"""kAI: the assistant for using koi (Claude Code in a terminal). See docs/kai.md."""
from __future__ import annotations

from koi.kai.home import HomeResult, docs_dir, ensure_home

# Fixed names shared by koi-kai, koi-dash, `koi down` and the uninstaller.
CONTAINER = "koi-kai"
IMAGE = "koi-kai:latest"
SESSION = "kai"  # the tmux session (session.sh)
RUN_VOLUME = "koi-kai-run"  # docker volume mounted at RUN_DIR in koi-kai and koi-dash
RUN_DIR = "/run/koi-kai"

__all__ = ["CONTAINER", "IMAGE", "RUN_DIR", "RUN_VOLUME", "SESSION", "HomeResult", "docs_dir", "ensure_home"]
