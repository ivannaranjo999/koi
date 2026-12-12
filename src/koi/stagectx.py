"""Compact context for each stage, built without AI: ctx/stages.md (earlier stages) and ctx/skeleton.md (code outline)."""

from __future__ import annotations

import ast
import re
from pathlib import Path

MAX_STAGE_LINES = 40
MAX_SKELETON_LINES = 150
_PER_SECTION = 4  # lines kept per handoff section
_LINE_WIDTH = 160

_SECTIONS = {"done": "Done", "decisions and why": "Decisions"}
_GENERIC = re.compile(r"^(?:(?:export\s+)?(?:async\s+)?(?:def|class|function|fn|func|interface|type|struct|enum|trait)"
                      r"\s+\w+|(?:export\s+)?const\s+\w+)")


def _clip(s: str) -> str:
    s = s.rstrip()
    return s if len(s) <= _LINE_WIDTH else s[:_LINE_WIDTH - 1] + "…"


def _sections(text: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    cur = None
    for line in text.splitlines():
        m = re.match(r"^##\s+(.*?)\s*$", line)
        if m:
            cur = m.group(1).lower()
            out.setdefault(cur, [])
        elif cur is not None and line.strip():
            out[cur].append(line.strip())
    return out


def stage_summary(handoffs: list[Path], max_lines: int = MAX_STAGE_LINES) -> str:
    """One block per earlier handoff: role, outcome, its Done and Decisions lines. '' without handoffs."""
    blocks: list[list[str]] = []
    for h in handoffs:
        try:
            text = h.read_text(errors="replace")
        except OSError:
            continue
        role = h.stem.split("-", 1)[-1] or h.stem
        secs = _sections(text)
        asks = any(
            k.startswith("questions for a human")
            and any(ln.strip(" -*.").lower() not in ("", "none", "n/a", "-") for ln in v)
            for k, v in secs.items()
        )
        block = [f"## {h.stem}: {role} — {'asked a human' if asks else 'handed off'}"]
        for key, label in _SECTIONS.items():
            lines = secs.get(key, [])
            for ln in lines[:_PER_SECTION]:
                block.append(_clip(f"- {label}: {ln.lstrip('-* ').strip()}"))
            if len(lines) > _PER_SECTION:
                block.append(f"- {label}: … ({len(lines) - _PER_SECTION} more lines in the handoff)")
        blocks.append(block)
    if not blocks:
        return ""
    out = ["# Earlier stages (trimmed; full text in ctx/handoffs/)"]
    # newest stages matter most: drop the oldest blocks first when over the cap
    kept: list[list[str]] = []
    room = max_lines - 1
    for block in reversed(blocks):
        block = block[:max(room, 0)]
        if not block:
            break
        kept.insert(0, block)
        room -= len(block)
        if room <= 0:
            break
    for block in kept:
        out += block
    return "\n".join(out[:max_lines]) + "\n"


def outline(path: Path, rel: str) -> list[str]:
    """Top-level def/class names with line numbers; no bodies. [] for unreadable or binary files."""
    try:
        text = path.read_text()
    except (OSError, UnicodeDecodeError):
        return []
    items: list[str] = []
    if rel.endswith(".py"):
        try:
            tree = ast.parse(text)
        except SyntaxError:
            tree = None
        if tree is not None:
            for n in tree.body:
                if isinstance(n, ast.ClassDef):
                    items.append(f"{n.lineno}: class {n.name}")
                    for m in n.body:
                        if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            items.append(f"{m.lineno}:   .{m.name}")
                elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    items.append(f"{n.lineno}: def {n.name}")
            return items
    for i, line in enumerate(text.splitlines(), 1):
        m = _GENERIC.match(line)
        if m:
            items.append(f"{i}: {_clip(m.group(0))}")
    return items


def skeleton(repo: Path, files: list[str], max_lines: int = MAX_SKELETON_LINES) -> str:
    """Outline of the given repo-relative files, capped at max_lines. '' when nothing to show."""
    out = ["# Code skeleton (names and line numbers only; open the file for bodies)"]
    root = repo.resolve()
    skipped = 0
    for rel in dict.fromkeys(files):
        p = repo / rel
        try:
            if p.is_symlink() or not p.is_file() or not p.resolve().is_relative_to(root):
                continue
        except OSError:
            continue
        items = outline(p, rel)
        if not items:
            continue
        if len(out) + 1 + len(items) > max_lines:
            room = max_lines - len(out) - 2
            if room < 1:
                skipped += 1
                continue
            items = items[:room] + [f"… {len(items) - room} more"]
        out.append(f"## {rel}")
        out += items
    if skipped:
        out = out[:max_lines - 1] + [f"… {skipped} more files not shown"]
    if len(out) == 1:
        return ""
    return "\n".join(out[:max_lines]) + "\n"
