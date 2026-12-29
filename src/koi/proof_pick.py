"""Which proof files a person sees when a run left more than koi keeps (T-620; pure rules, no AI).

The agent names the most important ones (`show_first` in result.json). The rest is a fair mix: the first word of a
name is its group (`phone-home-night.png`: phone), every group gets its turn, and inside a group the file goes first
whose words (home, night) were shown least so far, in this group and then in all.
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".webp"}


def kind(name: str) -> str:
    return "image" if Path(name).suffix.lower() in IMAGE_TYPES else "text"


def named(files: list[Path], show_first) -> tuple[list[Path], list[str]]:
    """The files the agent named, in its order, and the names that fit no file. `phone.png` and `out/shots/phone.png`
    both work; anything that is not a list of names counts as no choice."""
    found, missing = [], []
    for entry in show_first if isinstance(show_first, list) else []:
        if not isinstance(entry, str) or not entry.strip():
            continue
        path = Path(entry.strip())
        hit = next((f for f in files if f.name == path.name and path.parent.name in ("", f.parent.name)), None)
        if hit is None:
            missing.append(entry.strip()[:100])
        elif hit not in found:
            found.append(hit)
    return found, missing


def without_doubles(files: list[Path]) -> tuple[list[Path], list[tuple[Path, Path]]]:
    """The files with each picture once (the first name wins), and the doubles as (double, kept). Only pictures of the
    same size are read."""
    sizes = {}
    for f in files:
        if kind(f.name) == "image":
            try:
                sizes[f] = f.stat().st_size
            except OSError:
                pass  # collect says that it is unreadable
    same = Counter(sizes.values())
    kept, doubles, seen = [], [], {}
    for f in files:
        if same[sizes.get(f)] > 1:
            try:
                first = seen.setdefault(hashlib.sha256(f.read_bytes()).digest(), f)
            except OSError:
                first = f
            if first != f:
                doubles.append((f, first))
                continue
        kept.append(f)
    return kept, doubles


def _words(f: Path) -> list[str]:
    words = [w for w in re.split(r"[\W_]+", f.stem.lower()) if w]
    if len(words) > 1 and words[0].isdigit():  # `01-phone-home`: the number is an order, not a group
        words = words[1:]
    return words or [f.stem]


def _group(f: Path) -> tuple[str, str]:
    return kind(f.name), _words(f)[0]


def fair_mix(files: list[Path], chosen: list[Path] = ()) -> Iterator[Path]:
    """All `files`, so that any first part of them is a mix; `chosen` are shown already and count."""
    groups: dict[tuple[str, str], list[Path]] = {}
    for f in files:
        groups.setdefault(_group(f), []).append(f)
    place, of_kind = {}, Counter()
    for g in sorted(groups):  # pictures and texts take turns, so many groups of one cannot push out the other
        place[g] = (of_kind[g[0]], g[0])
        of_kind[g[0]] += 1
    taken, shown, shown_in = Counter(), Counter(), Counter()

    def show(f: Path) -> None:
        g, words = _group(f), _words(f)
        taken[g] += 1
        shown.update(words)
        shown_in.update((g, w) for w in words)

    def seen_before(f: Path) -> tuple[float, float]:
        g, words = _group(f), _words(f)
        return sum(shown_in[g, w] for w in words) / len(words), sum(shown[w] for w in words) / len(words)

    for f in chosen:
        show(f)
    while groups:
        g = min(groups, key=lambda x: (taken[x], place[x]))
        f = min(groups[g], key=seen_before)
        groups[g].remove(f)
        if not groups[g]:
            del groups[g]
        show(f)
        yield f
