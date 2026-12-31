"""koi's licence: the files agree on it, ship the third-party texts and name the source."""
import hashlib
import re
import tomllib
from pathlib import Path

from koi import __version__, licence, lifecycle
from koi.commands.cli_help import top_help
from koi.web import assets
from koi.web.api_board import overview

ROOT = Path(__file__).resolve().parents[1]
# The official text, https://www.gnu.org/licenses/agpl-3.0.txt, with nothing added.
AGPL_SHA256 = "0d96a4ff68ad6d4b6f1f30f713b18d5184912ba8dd389f86aa7710db079abcb0"


def test_licence_text_is_the_official_one():
    assert hashlib.sha256((ROOT / "LICENSE").read_bytes()).hexdigest() == AGPL_SHA256


def test_every_place_names_the_same_licence():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["license"] == licence.SPDX == "AGPL-3.0-only"
    assert {"LICENSE", "NOTICE"} <= set(project["license-files"])
    assert licence.SPDX in (ROOT / "README.md").read_text(encoding="utf-8")
    notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
    assert licence.SPDX in notice and licence.SOURCE_REPO in notice and "section 7" in notice


def test_notice_names_every_bundled_part():
    notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
    texts = [f.name for f in (assets.STATIC / "vendor").iterdir() if re.search(r"LICENSE|OFL", f.name)]
    assert texts and all(name in notice for name in texts)
    assert "src/koi/skills/frontend-design/" in notice


def test_source_url_is_the_release_tag_or_the_repository():
    assert licence.source_url("1.2.3") == f"{licence.SOURCE_REPO}/tree/v1.2.3"
    assert licence.source_url("0+unknown") == licence.SOURCE_REPO
    assert lifecycle.DEFAULT_REPO == licence.SOURCE_REPO


def test_help_names_licence_and_source():
    assert f"\n{licence.SPDX}, source: {licence.source_url(__version__)}\n" in top_help()


def test_dashboard_gets_the_source_of_the_running_version():
    assert overview()["source"] == licence.source_url(__version__)
