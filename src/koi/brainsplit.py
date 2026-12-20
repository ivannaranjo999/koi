"""Keep brain notes under the line limit without dropping content (pure functions, stdlib only).

`split_note` turns an oversize note into an index note plus sub-notes (recursively). `archive` moves older
entries of the append-only notes (Log, Decisions) into dated archive notes. `fix_section_links` repoints
`[[Note#Heading]]` links after a split. Nothing here decides *when* to run; callers do.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path

from koi.brain import _WIKILINK, _split_frontmatter, _with_updated, _write_atomic, valid_name

MIN_LINES = 20  # smaller limits are clamped so the recursion always ends
INDEX_HEADING = "Sub-notes"
_MAX_DEPTH = 6  # markdown has six heading levels; deeper notes are cut at blank lines
_DESC_MAX = 100
_NAME_MAX = 40
_SEP_ROW = re.compile(r"\s*\|?[\s:|-]+")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_ARCHIVE = re.compile(r"^(Log|Decisions) (\d{4}-\d{2})(?: part (\d{1,3}))?\.md$")
_SECTION_LINK = re.compile(r"\[\[([^\[\]|#\n]+)#([^\[\]|\n]+)(\|[^\[\]\n]*)?\]\]")
_HEADING = re.compile(r"^(#{2,3}) +(.+?)\s*$")
_ARCHIVE_KINDS = {"Log.md": "Log", "Decisions.md": "Decisions"}
OLDER_ENTRIES = "Older entries: "
OLDER = "Older: "


def _nlines(text: str) -> int:
    return text.count("\n") + (0 if text.endswith("\n") or not text else 1)


# --- names -----------------------------------------------------------------

def _clean(heading: str, n: int) -> str:
    h = re.sub(r"[^A-Za-z0-9 _-]", " ", heading)
    h = re.sub(r"\s+", " ", h).strip()[:_NAME_MAX].strip()
    return h or f"Part {n}"


def sub_name(parent_stem: str, heading: str, taken: Iterable[str] = (), n: int = 1) -> str:
    """File name of a sub-note: `<parent> - <heading>.md`, unique among `taken` (case-insensitive).

    `Map` parts are `Map - Index - <heading>` (never look like areas), `Brief` parts `Brief - <heading>`.
    Raises ValueError when the parent cannot have sub-notes (e.g. Log)."""
    used = {t.lower() for t in taken}
    prefixes = [{"Map": "Map - Index"}.get(parent_stem, parent_stem)]
    for root in ("Map", "Brief"):  # fallback when the parent stem is too long for a valid name
        if parent_stem.startswith(root) and root not in prefixes:
            prefixes.append(root)
    h = _clean(heading, n)
    for prefix in prefixes:
        for variant in (h, h[:20].strip() or h, h[:8].strip() or h, f"Part {n}", f"P{n}"):
            base = f"{prefix} - {variant}"
            cand, k = f"{base}.md", 1
            while cand.lower() in used:
                k += 1
                cand = f"{base} {k}.md"
            if valid_name(cand):
                return cand
    raise ValueError(f"{parent_stem}: cannot name a sub-note")


# --- split -----------------------------------------------------------------

def _tags(front: str) -> list[str]:
    m = re.search(r"^tags:\s*\[(.*?)\]\s*$", front, re.M)
    if m:
        return [t.strip().strip("'\"") for t in m.group(1).split(",") if t.strip()]
    out: list[str] = []
    in_block = False
    for ln in front.splitlines():
        if ln.startswith("tags:"):
            in_block = True
        elif in_block and ln.lstrip().startswith("- "):
            out.append(ln.lstrip()[2:].strip().strip("'\""))
        elif in_block:
            break
    return out


def _sub_front(tags: list[str], day: str) -> str:
    all_tags = list(dict.fromkeys([*tags, "split"]))
    return f"---\ntags: [{', '.join(all_tags)}]\nupdated: {day}\n---\n"


def _leading(lines: list[str]) -> list[str]:
    """Leading title/up/blank/heading lines that stay with the index of a note."""
    n = 0
    while n < len(lines) and (not lines[n].strip() or lines[n].startswith(("#", "Up: "))):
        n += 1
    return lines[:n]


def _sections(lines: list[str], marker: str) -> tuple[list[str], list[tuple[str, list[str]]]]:
    pre: list[str] = []
    secs: list[tuple[str, list[str]]] = []
    cur: list[str] | None = None
    fence = False
    for ln in lines:
        if ln.lstrip().startswith(("```", "~~~")):
            fence = not fence
        elif not fence and ln.startswith(marker):
            cur = [ln]
            secs.append((ln[len(marker):].strip(), cur))
            continue
        (cur if cur is not None else pre).append(ln)
    return pre, secs


def _desc(lines: list[str]) -> str:
    for ln in lines:
        s = ln.strip()
        if s and not s.startswith("#") and not s.startswith("Up: "):
            return s[:_DESC_MAX].rstrip()
    return ""


def _table_header(content: list[str], end: int) -> list[str]:
    """Header + separator rows of the table that the cut before `end` lands in (else [])."""
    if not (0 < end < len(content) and content[end - 1].lstrip().startswith("|")
            and content[end].lstrip().startswith("|")):
        return []
    s = end - 1
    while s > 0 and content[s - 1].lstrip().startswith("|"):
        s -= 1
    if s + 1 < end and "-" in content[s + 1] and _SEP_ROW.fullmatch(content[s + 1]):
        return content[s:s + 2]
    return []


def _cut(content: list[str], cap: int) -> list[list[str]]:
    """Chunks of at most `cap` lines, cut after blank lines when possible; tables repeat their header."""
    parts: list[list[str]] = []
    prefix: list[str] = []
    i = 0
    while i < len(content):
        room = cap - len(prefix)
        if len(content) - i <= room:
            parts.append(prefix + content[i:])
            break
        cut = room
        for j in range(room - 1, room // 2 - 1, -1):
            if not content[i + j].strip():
                cut = j + 1
                break
        end = i + cut
        parts.append(prefix + content[i:end])
        prefix = _table_header(content, end)
        i = end
    return parts


def split_note(name: str, text: str, max_lines: int, day: str, taken: Iterable[str] = ()) -> dict[str, str]:
    """`{name: text}` unchanged when it fits, else an ordered dict: index note first, then sub-notes.

    Every output fits `max_lines` (at least 20) and every original body line is in exactly one output note;
    only index/title/`Up:` lines and repeated table headers are added."""
    max_lines = max(max_lines, MIN_LINES)
    used = {t.lower() for t in taken} | {name.lower()}
    out: dict[str, str] = {}
    _split(name, text, max_lines, day, used, 2, out)
    return out


def _split(name: str, text: str, max_lines: int, day: str, used: set[str], depth: int,
           out: dict[str, str]) -> None:
    if _nlines(text) <= max_lines:
        out[name] = text
        return
    stem = name[:-3]
    front, body = _split_frontmatter(text)
    tags = _tags(front)
    lines = body.splitlines()
    pre, secs = _sections(lines, "#" * depth + " ") if depth <= _MAX_DEPTH else (lines, [])
    old_links: list[str] = []  # lines of an earlier `## Sub-notes` index: they stay in the index
    pieces: list[tuple[str, list[str]]] = []  # (heading, body lines)
    seen_index = False
    for heading, sec in secs:
        if heading.lower() == INDEX_HEADING.lower() and not seen_index:
            seen_index = True
            old_links = [ln for ln in sec[1:] if ln.strip()]
        else:
            pieces.append((heading, sec))
    if not pieces and not seen_index:  # no sub-headings: cut at blank lines
        lead = _leading(lines)
        pre = lead
        content = lines[len(lead):]
        pieces = [(f"Part {k}", part) for k, part in enumerate(_cut(content, max_lines - 9), 1)]
    else:
        lead = _leading(pre)
        extra = pre[len(lead):]
        if len(extra) > max_lines // 3:
            pieces.insert(0, ("Overview", extra))
            pre = lead
    subs: dict[str, str] = {}

    def alloc(heading: str, n: int) -> str:
        nm = sub_name(stem, heading, used, n)
        used.add(nm.lower())
        return nm

    links = list(old_links)
    for k, (heading, sec) in enumerate(pieces, 1):
        nm = alloc(heading, k)
        sub_text = (_sub_front(tags, day) + f"# {stem}: {heading}\nUp: [[{stem}]]\n\n" + "\n".join(sec) + "\n")
        _split(nm, sub_text, max_lines, day, used, depth + 1, subs)
        link = f"- [[{nm[:-3]}]]"
        d = _desc(sec)
        link = f"{link}: {d}" if d else link
        if f"[[{nm[:-3]}]]" not in "\n".join(old_links):
            links.append(link)
    new_front = _with_updated(front, day)
    head = list(pre) + ([""] if pre and pre[-1].strip() else [])
    room = max_lines - _nlines(new_front) - len(head) - 1
    group = max_lines - 8
    while len(links) > max(room, 1) and len(links) > 1:
        grouped: list[str] = []
        for k in range(0, len(links), group):
            chunk = links[k:k + group]
            n = k // group + 1
            nm = alloc(f"Part {n}", n)
            sub = [f"# {stem}: Part {n}", f"Up: [[{stem}]]", "", f"## {INDEX_HEADING}", *chunk]
            subs[nm] = _sub_front(tags, day) + "\n".join(sub) + "\n"
            grouped.append(f"- [[{nm[:-3]}]]: Part {n}")
        links = grouped
    index = new_front + "\n".join(head + [f"## {INDEX_HEADING}", *links]) + "\n"
    out[name] = index
    out.update(subs)


# --- archive ---------------------------------------------------------------

def _blocks(lines: list[str], day: str) -> list[tuple[str, list[str]]]:
    """(month, lines) per entry: a line with a date plus the undated lines below it.
    Undated lines before the first dated one go with the first dated entry."""
    blocks: list[tuple[str, list[str]]] = []
    pending: list[str] = []
    for ln in lines:
        m = _DATE.search(ln)
        if m:
            blocks.append((m.group(0)[:7], pending + [ln]))
            pending = []
        elif blocks:
            blocks[-1][1].append(ln)
        else:
            pending.append(ln)
    if pending:
        blocks.append((day[:7], pending))
    return blocks


def _paginate(lines: list[str], cap: int) -> list[list[str]]:
    """Pages of at most `cap` lines, starting a new page at a dated line when one is near the end."""
    pages: list[list[str]] = []
    i = 0
    while i < len(lines):
        if len(lines) - i <= cap:
            pages.append(lines[i:])
            break
        cut = cap
        for j in range(cap, cap // 2 - 1, -1):
            if _DATE.search(lines[i + j]):
                cut = j
                break
        pages.append(lines[i:i + cut])
        i += cut
    return pages


def _archive_name(kind: str, month: str, part: int) -> str:
    return f"{kind} {month}.md" if part == 1 else f"{kind} {month} part {part}.md"


def _archive_body(text: str) -> list[str]:
    """Entry lines of an archive note: no frontmatter, title, `Older:` line or the blank lines after them."""
    lines = _split_frontmatter(text)[1].splitlines()
    out: list[str] = []
    head = True
    for ln in lines:
        if head and (not ln.strip() or ln.startswith("# ") or ln.startswith(OLDER)):
            continue
        head = False
        out.append(ln)
    return out


def _archive_text(kind: str, month: str, part: int, older: str | None, lines: list[str], day: str) -> str:
    title = f"# {kind} {month}" + (f" part {part}" if part > 1 else "")
    head = [title] + ([f"{OLDER}[[{older[:-3]}]]"] if older else []) + [""]
    return f"---\ntags: [archive]\nupdated: {day}\n---\n" + "\n".join(head + lines) + "\n"


def archive(brain_dir: Path, name: str, max_lines: int, day: str) -> list[str]:
    """Move older entries of Log.md / Decisions.md into `<Log|Decisions> YYYY-MM[ part N].md`.

    Log keeps its newest (top) entries, Decisions its newest (bottom) ones, with an `Older entries:` link to the
    newest archive. Archives chain with `Older:` links. Returns the archive names written; no-op (and `[]`)
    when the note fits or nothing can move."""
    kind = _ARCHIVE_KINDS.get(name)
    path = brain_dir / name
    if kind is None or not path.is_file():
        return []
    max_lines = max(max_lines, MIN_LINES)
    text = path.read_text()
    if _nlines(text) <= max_lines:
        return []
    front, body = _split_frontmatter(text)
    lines = body.splitlines()
    n = 0
    while n < len(lines) and (not lines[n].strip() or lines[n].startswith(("#", OLDER_ENTRIES))):
        n += 1
    header = [ln for ln in lines[:n] if not ln.startswith(OLDER_ENTRIES)]
    blocks = _blocks(lines[n:], day)
    newest_first = kind == "Log"
    new_front = _with_updated(front, day)
    room = max_lines - _nlines(new_front) - len(header) - 1
    order = blocks if newest_first else blocks[::-1]
    kept = 0
    used = 0
    for _, ls in order:
        if used + len(ls) > room:
            break
        used += len(ls)
        kept += 1
    moved = order[kept:]
    if not moved:
        return []
    kept_blocks = order[:kept]
    if not newest_first:
        moved, kept_blocks = moved[::-1], kept_blocks[::-1]  # back to file order
    by_month: dict[str, list[str]] = {}
    for month, ls in moved:
        by_month.setdefault(month, []).extend(ls)
    # existing archives: month -> {part: file}
    existing: dict[str, dict[int, Path]] = {}
    for f in brain_dir.glob(f"{kind} *.md"):
        m = _ARCHIVE.match(f.name)
        if m and m.group(1) == kind and valid_name(f.name):
            existing.setdefault(m.group(2), {})[int(m.group(3) or 1)] = f
    cap = max_lines - 7
    pages: dict[str, list[list[str]]] = {}
    for month, new_lines in by_month.items():
        old: list[str] = []
        for _, f in sorted(existing.get(month, {}).items()):
            old.extend(_archive_body(f.read_text()))
        merged = new_lines + old if newest_first else old + new_lines
        pages[month] = _paginate(merged, cap)
    # chain: oldest -> newest (Log parts run newest..oldest inside a month)
    months = sorted(set(existing) | set(pages))
    chain: list[str] = []
    contents: dict[str, list[str] | None] = {}
    for month in months:
        if month in pages:
            parts = {k + 1: pg for k, pg in enumerate(pages[month])}
        else:
            parts = {k: None for k in existing[month]}
        nums = sorted(parts, reverse=newest_first)
        for k in nums:
            nm = _archive_name(kind, month, k)
            chain.append(nm)
            contents[nm] = parts[k]
    written: list[str] = []
    for i, nm in enumerate(chain):
        older = chain[i - 1] if i else None
        pg = contents[nm]
        f = brain_dir / nm
        if pg is None:
            new_text = _set_older(f.read_text(), older)
        else:
            m = _ARCHIVE.match(nm)
            assert m
            new_text = _archive_text(kind, m.group(2), int(m.group(3) or 1), older, pg, day)
        if not f.is_file() or f.read_text() != new_text:
            _write_atomic(f, new_text)
            written.append(nm)
    newest = chain[-1]
    kept_lines = [ln for _, ls in kept_blocks for ln in ls]
    note = (_with_updated(front, day) + "\n".join(header + [f"{OLDER_ENTRIES}[[{newest[:-3]}]]"] + kept_lines)
            + "\n")
    _write_atomic(path, note)
    return written


def _set_older(text: str, older: str | None) -> str:
    """An untouched archive only changes its `Older:` line (right after the title)."""
    lines = [ln for ln in text.split("\n") if not ln.startswith(OLDER)]
    if older:
        for i, ln in enumerate(lines):
            if ln.startswith("# "):
                lines.insert(i + 1, f"{OLDER}[[{older[:-3]}]]")
                break
    return "\n".join(lines)


# --- links -----------------------------------------------------------------

def fix_section_links(brain_dir: Path) -> list[str]:
    """Rewrite `[[X#Heading]]` to `[[<sub-note>]]` when X has a `## Sub-notes` section linking the sub-note that
    holds that heading (searched breadth-first through nested indexes). Returns `<note>: [[old]] -> [[new]]`."""
    if not brain_dir.is_dir():
        return []
    texts: dict[str, str] = {}
    for f in sorted(brain_dir.glob("*.md")):
        try:
            texts[f.stem] = f.read_text()
        except (OSError, UnicodeDecodeError):
            continue

    def index_links(text: str) -> list[str]:
        out: list[str] = []
        in_sec = False
        for ln in text.splitlines():
            if ln.startswith("## "):
                in_sec = ln[3:].strip().lower() == INDEX_HEADING.lower()
            elif in_sec:
                out.extend(m.group(1).strip() for m in _WIKILINK.finditer(ln))
        return out

    def headings(text: str) -> set[str]:
        return {m.group(2).strip().lower() for ln in text.splitlines() if (m := _HEADING.match(ln))}

    def locate(x: str, heading: str) -> str | None:
        queue = [s for s in index_links(texts[x]) if s in texts]
        seen = {x}
        while queue:
            sub = queue.pop(0)
            if sub in seen:
                continue
            seen.add(sub)
            if heading in headings(texts[sub]):
                return sub
            queue.extend(s for s in index_links(texts[sub]) if s in texts)
        return None

    changes: list[str] = []
    for stem, text in texts.items():
        def repl(m: re.Match[str]) -> str:
            x, heading = m.group(1).strip(), m.group(2).strip().lower()
            if x not in texts or heading in headings(texts[x]) or not index_links(texts[x]):
                return m.group(0)
            sub = locate(x, heading)
            if sub is None:
                return m.group(0)
            new = f"[[{sub}{m.group(3) or ''}]]"
            changes.append(f"{stem}: {m.group(0)} -> {new}")
            return new
        new_text = _SECTION_LINK.sub(repl, text)
        if new_text != text:
            _write_atomic(brain_dir / f"{stem}.md", new_text)
    return changes
