"""Did a ticket change the format of a whole file: its line endings, byte order mark or encoding (git only, no AI)?

Editors and scripts do that silently. In an existing project the diff then shows every line, `git blame` is lost, and
old tools may not read the file any more. The damage gate sends such a change back."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from koi import codesize, damage, gitcore

ENDINGS = {b"\r\n": "CRLF", b"\n": "LF", b"\r": "CR"}
MARKS = {b"\xef\xbb\xbf": "UTF-8", b"\xff\xfe": "UTF-16 LE", b"\xfe\xff": "UTF-16 BE"}
MIN_LINES = 10  # fewer lines with a new ending count only when they are most of the file
HIGH = bytes(range(128, 256))
ASKED = bytes(range(128)) + b"?" * 128  # what a script that cannot write a character leaves of it
LOST = "\ufffd".encode()
EIGHT_BIT = "not UTF-8 (Latin-1, Windows-1252 or similar)"


@dataclass(frozen=True)
class Change:
    path: str
    what: str  # "line endings CRLF → LF"


def _text(data: bytes) -> tuple[str, bytes] | None:
    """(name of the byte order mark or "", the content without it, UTF-16 as UTF-8); None for binary data."""
    mark = next((m for m in MARKS if data.startswith(m)), b"")
    body = data[len(mark):]
    if len(mark) == 2:
        try:
            return MARKS[mark], body.decode("utf-16-le" if mark == b"\xff\xfe" else "utf-16-be").encode()
        except UnicodeDecodeError:
            return None
    return None if b"\0" in body else (MARKS.get(mark, ""), body)


def _mark_change(old: str, new: str) -> str:
    if old == new:
        return ""
    if "UTF-16" in old + new:
        return f"encoding {old or 'UTF-8'} → {new or 'UTF-8'}"
    return "byte order mark removed" if old else "byte order mark added"


def _by_ending(data: bytes) -> dict[bytes, Counter]:
    out: dict[bytes, Counter] = {}
    for line in data.splitlines(keepends=True):
        end = next((e for e in ENDINGS if line.endswith(e)), b"")
        if end:
            out.setdefault(end, Counter())[line[:-len(end)]] += 1
    return out


def _ending_change(old: bytes, new: bytes) -> str:
    """Most lines of one ending that are still in the file have another one now, or the only ending is gone."""
    was, now = _by_ending(old), _by_ending(new)
    if len(was) == 1 and now and not was.keys() & now.keys():
        return f"line endings {ENDINGS[next(iter(was))]} → {ENDINGS[max(now, key=lambda e: now[e].total())]}"
    kept = {end: (lines & now.get(end, Counter())).total() for end, lines in was.items()}
    for end, lines in was.items():
        gone = lines - now.get(end, Counter())
        for other in now.keys() - {end}:
            moved = (gone & (now[other] - was.get(other, Counter()))).total()
            if moved > kept[end] and (moved >= MIN_LINES or moved > sum(kept.values())):
                return f"line endings {ENDINGS[end]} → {ENDINGS[other]} ({moved} lines)"
    return ""


def _special_lines(data: bytes) -> tuple[set[bytes], set[bytes]]:
    """The lines with characters outside ASCII: (valid as UTF-8, not valid)."""
    good, bad = set(), set()
    for line in data.splitlines():
        if not line.isascii():
            try:
                line.decode("utf-8")
                good.add(line)
            except UnicodeDecodeError:
                bad.add(line)
    return good, bad


def _plain(lines: set[bytes]) -> set[bytes]:
    """The ASCII part of each line: the same in every encoding that extends ASCII."""
    return {line.translate(None, HIGH) for line in lines}


def _encoding_change(old: bytes, new: bytes) -> str:
    """Most lines with special characters that are still in the file have them in another encoding, or lost them."""
    (good, bad), (now_good, now_bad) = _special_lines(old), _special_lines(new)
    if len(bad) > len(good):
        gone, kept = bad - now_bad, len(bad & now_bad)
        moved = len(_plain(gone) & _plain(now_good))
        if moved > kept or (now_good - good and not now_bad):
            lost = "; special characters were lost" if LOST in new and LOST not in old else ""
            return f"encoding {EIGHT_BIT} → UTF-8{lost}"
        lines = set(new.splitlines())
        if sum(line.translate(ASKED) in lines for line in gone) > kept:
            return "special characters replaced by `?`"
    elif good:
        moved = len(_plain(good - now_good) & _plain(now_bad))
        if moved > len(good & now_good):
            return f"encoding UTF-8 → {EIGHT_BIT}"
    return ""


def compare(old: bytes, new: bytes, endings: bool = True) -> str:
    """What changed in the format of the file as a whole, "" when nothing did. `endings`: also look at line endings."""
    a, b = _text(old), _text(new)
    if a is None or b is None or not a[1] or not b[1]:
        return ""
    return ", ".join(x for x in (_mark_change(a[0], b[0]), _encoding_change(a[1], b[1]),
                                 _ending_change(a[1], b[1]) if endings else "") if x)


def changes(repo: Path, base: str, head: str) -> list[Change]:
    """The files `base...head` modified (or moved) whose format changed as a whole. Raises GitError when git cannot
    tell. Generated and vendored files do not count, nor line endings that `.gitattributes` leaves to git."""
    start = gitcore.git("merge-base", base, head, cwd=repo)
    rows = damage._numstat(damage._diff(repo, f"{base}...{head}", "--numstat", "-z", "--diff-filter=MR"))
    paths = [new for _, new, _, _ in rows]
    generated, attrs = codesize.vendored(repo, paths), gitcore.attributes(repo, paths, "text", "eol")
    out = []
    for old, new, _, _ in rows:
        if new in generated or damage.generated(new):
            continue
        a, b = gitcore.file_at(repo, start, old), gitcore.file_at(repo, head, new)
        if a is None or b is None:  # a submodule
            continue
        by_git = attrs.get(new, {})
        what = compare(a, b, endings=by_git.get("text") != "set" and by_git.get("eol") not in ("lf", "crlf"))
        if what:
            out.append(Change(new, what))
    return out


def short(found: list[Change]) -> str:
    return "; ".join(f"{c.path}: {c.what}" for c in found[:3]) + ("; ..." if len(found) > 3 else "")


def note(tid: str, found: list[Change]) -> str:
    """The handoff for a coding run whose diff goes back before review."""
    lines = [f"# {tid} · coordinator", "## The format of whole files was changed: the ticket did not go to review",
             "This project keeps its old files as they are. The branch rewrites these from top to bottom:"]
    lines += [f"- {c.path}: {c.what}" for c in found[:20]]
    if len(found) > 20:
        lines.append(f"- and {len(found) - 20} more")
    lines += ["## Next step",
              "Take each file back (`git checkout $(git merge-base origin/main HEAD) -- <file>`; for a moved file use "
              "its old name) and make only the ticket's change again, with a tool that keeps the other bytes. In Python "
              '`open(path, encoding="latin-1", newline="")`, for reading and for writing, keeps every byte; write new '
              "special characters in the file's own encoding. Check with `git diff --stat`: only your lines may count. "
              "A `removal_reason` does not cover this."]
    return "\n".join(lines) + "\n"
