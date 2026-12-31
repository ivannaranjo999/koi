"""koi's own licence and where its source is: the one place the dashboard and `koi -h` read them.

The AGPL (section 13) asks whoever changes koi and lets others use it over a network to offer them that
changed source: point `SOURCE_REPO` at yours.
"""
from __future__ import annotations

import re

SPDX = "AGPL-3.0-only"
SOURCE_REPO = "https://github.com/ivannaranjo999/koi"

_RELEASE = re.compile(r"\d+\.\d+\.\d+")


def source_url(version: str) -> str:
    """The source of this version: its release tag, or the repository when the version names none."""
    return f"{SOURCE_REPO}/tree/v{version}" if _RELEASE.fullmatch(version) else SOURCE_REPO
