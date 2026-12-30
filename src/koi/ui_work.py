"""Tickets that change how a user interface looks, and the design guide their coding runs get in the prompt.

Pure rules, no AI. The guide is the text of the skill `frontend-design`: the user's own one from `config/skills/`,
else the copy koi ships in `src/koi/skills/frontend-design/`. It goes into the prompt itself because agents did
not open a file they were only told about. `koi get skills` lists it, but nobody needs to assign it to a role.
"""

from __future__ import annotations

import re
from pathlib import Path, PurePosixPath
from typing import Iterable

from koi import skills
from koi.board import Ticket
from koi.brain_rules import _split_frontmatter
from koi.workflow import BUILD_ROLES

GUIDE = "frontend-design"
BUNDLED = Path(__file__).resolve().parent / "skills" / GUIDE
BUILT_IN = (f"{GUIDE} is koi's built-in design guide for UI tickets: `koi set config skills.design_guide false` "
            "(--global: all projects) switches it off, your own skill of that name (`koi create skill PATH`) replaces it")

UI_SUFFIXES = frozenset(".css .scss .sass .less .styl .pcss .html .htm .tsx .jsx .vue .svelte .astro .qml .xaml "
                        ".storyboard .xib".split())
UI_FOLDERS = frozenset(("css", "styles", "stylesheets"))  # `static/css/*` names no suffix
TEST_FOLDERS = frozenset(("test", "tests", "__tests__", "fixtures"))
_TEST_FILE = re.compile(r"\.(test|spec)\.\w+$")

# Only words that name the look of a screen. Not here because they mostly mean something else: look, design, page,
# style, theme, screen, view, colour. A word inside a path or a longer name (`dashboard.py`, `ui-check`) does not count.
_WORDS = re.compile(
    r"(?<![\w./-])(?:"
    r"dashboards?|css|stylesheets?|ui|user interfaces?|(?:dark|light)[ -](?:mode|theme)|fonts?|typography|"
    r"re-?design(?:s|ed|ing)?|restyl(?:es?|ed|ing)|(?:new|fresh|modern) look|look and feel|landing pages?|"
    r"colou?r (?:scheme|palette)s?|"
    r"(?<!file )(?<!files )(?<!folder )(?<!directory )(?<!disk )(?<!repo )(?<!repository )(?<!code )(?<!data )"
    r"(?<!memory )(?<!keyboard )(?<!module )(?<!package )(?<!project )layouts?"
    r")(?![\w/-]|\.\w)", re.I)


def is_ui_file(name: str) -> bool:
    """Whether a file is part of what a user interface looks like, by its name (tests are not)."""
    path = PurePosixPath(name.lower())
    if TEST_FOLDERS & set(path.parts) or _TEST_FILE.search(path.name):
        return False
    return path.suffix in UI_SUFFIXES or bool(UI_FOLDERS & set(path.parts))


def is_design(ticket: Ticket, ran: Iterable[str] = ()) -> bool:
    """Whether the ticket is design work, which a `when: design` gate asks a person about: a uiux ticket (`ran`: the
    roles that already worked on it), or one its coding agent marked with `"design": true` in result.json, because a
    builder takes ideas that nobody gave a role. Never by pictures, files or words: those hit other tickets too."""
    then = ticket.meta.get("then_roles")
    roles = (ticket.role, *(then if isinstance(then, list) else [then]), *ran)
    return "uiux" in roles or ticket.meta.get("design") is True


def is_ui(ticket: Ticket) -> bool:
    """Whether the ticket changes how a user interface looks: design work, else by the files it names, and only
    without files by clear words in its title or Goal."""
    if is_design(ticket):
        return True
    if ticket.touches:
        return any(is_ui_file(f) for f in ticket.touches)
    return bool(_WORDS.search(f"{ticket.title}\n{_section(ticket.body, 'Goal')}"))


def _section(body: str, name: str) -> str:
    m = re.search(rf"^##\s+{re.escape(name)}\s*$(.*?)(?=^##\s|\Z)", body or "", re.S | re.M | re.I)
    return m.group(1).strip() if m else ""


def gives_guide(cfg, role: str) -> bool:
    """Whether the runs of this role get the guide when their ticket changes a user interface."""
    return role in BUILD_ROLES and cfg.skills.design_guide


def _text(folder: Path) -> str:
    return _split_frontmatter((folder / "SKILL.md").read_text(encoding="utf-8", errors="replace"))[1].strip()


def guide_folder() -> Path:
    """Where the guide comes from: the user's own `frontend-design` skill when it has a text, else the shipped one."""
    own = skills.discover().get(GUIDE)
    return own.path if own and _text(own.path) else BUNDLED


def design_guide() -> str:
    """The guide without its front matter."""
    return _text(guide_folder())
