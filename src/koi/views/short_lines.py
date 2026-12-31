"""Short lines for `koi get digest`: the fact first, then the number, no columns and no bars (docs/glance-more.md)."""
from __future__ import annotations

from koi import glance
from koi.views import status as status_view

LINE = 60  # characters; titles and commands may be cut or run over
MAX_ROWS = 5  # rows of one list, then "+N more"


def mark(name: str, unicode: bool = True) -> str:
    return glance.symbol(name, unicode)


def flow(parts: list[str], unicode: bool = True) -> list[str]:
    """`a · b · c` in lines of at most LINE characters; a part is never cut."""
    sep, lines = " · " if unicode else ", ", []
    for p in parts:
        if lines and len(lines[-1] + sep + p) <= LINE:
            lines[-1] += sep + p
        else:
            lines.append(p)
    return lines


def capped(rows: list[list[str]], where: str = "", cap: int = MAX_ROWS) -> list[str]:
    """The lines of the first `cap` rows, then how many rows are left out and where they are."""
    out = [line for row in rows[:cap] for line in row]
    if len(rows) > cap:
        out.append(f"+{len(rows) - cap} more" + (f": {where}" if where else ""))
    return out


def header(name: str, alive: bool, paused: dict | None, running: int, maximum: int, count: int,
           unicode: bool = True) -> list[str]:
    """The line "koi shop  ● 1 of 2 agents working   needs you 3"; a pause takes the place of the agents and may need a
    second line."""
    n = running if alive else 0
    state = status_view.pause_word(paused, n)
    if not alive:
        state = " · ".join(x for x in (glance.STOPPED, status_view.pause_word(paused)) if x)
    state = state or glance.headline("full", n, maximum)
    top = f"koi {name}  {mark('on', unicode)} {glance.plain_words(state, unicode)}"
    need = f"needs you {count}"
    return [f"{top}   {need}"] if len(top) + len(need) + 3 <= LINE else [top, need]
