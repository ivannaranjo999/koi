"""The board: a folder of markdown tickets with YAML front matter.

Only the coordinator changes the fields in OWNED; humans may edit everything else.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

STATUSES = (
    "backlog",  # needs a plan (planner)
    "planned",  # plan ready, waiting for a programmer
    "in_progress",  # programmer / uiux working, or rework after review/test
    "review",  # reviewer
    "testing",  # tester
    "ready_to_merge",  # human merges the branch
    "done",
    "needs_human",
    "paused",
)
OWNED = ("status", "attempts", "bounces", "conflicts", "branch", "pr", "return_to", "updated",
         "integrated", "conflict_with_base")

_FRONT = re.compile(r"\A---\n(.*?)\n---\n?(.*)\Z", re.S)
_ID = re.compile(r"^T-(\d+)")


def now_str() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M")


def slugify(text: str, limit: int = 40) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:limit].rstrip("-") or "ticket"


def _plain(value: Any) -> Any:
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()
    return value


def _as_list(raw: Any) -> list[str]:
    """A front-matter list of ids (a bare value counts as a one-item list), blanks dropped."""
    return [x for x in (str(v).strip() for v in (raw if isinstance(raw, list) else [raw])) if x]


def parse(text: str) -> tuple[dict[str, Any], str]:
    m = _FRONT.match(text)
    if not m:
        return {}, text
    meta = yaml.safe_load(m.group(1)) or {}
    if not isinstance(meta, dict):
        raise ValueError("ticket front matter must be a mapping")
    return {k: _plain(v) for k, v in meta.items()}, m.group(2)


def render(meta: dict[str, Any], body: str) -> str:
    head = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True, width=1000).strip()
    return f"---\n{head}\n---\n{body if body.startswith(chr(10)) else chr(10) + body}"


@dataclass
class Ticket:
    path: Path
    meta: dict[str, Any]
    body: str

    @property
    def id(self) -> str:
        return str(self.meta.get("id", ""))

    @property
    def title(self) -> str:
        return str(self.meta.get("title", ""))

    @property
    def status(self) -> str:
        return str(self.meta.get("status", "backlog"))

    @property
    def role(self) -> str:
        return str(self.meta.get("role") or "auto")

    @property
    def priority(self) -> int:
        try:
            return int(self.meta.get("priority", 3))
        except (TypeError, ValueError):
            return 3

    @property
    def depends_on(self) -> list[str]:
        deps = self.meta.get("depends_on") or []
        return [str(d) for d in (deps if isinstance(deps, list) else [deps])]

    @property
    def ships_with(self) -> list[str]:
        """Tickets that must merge together with this one, as one group (never alone)."""
        return [normalize_id(x) for x in _as_list(self.meta.get("ships_with") or [])]

    @property
    def touches(self) -> list[str]:
        """Files or globs this ticket is expected to change (a scheduling hint, optional)."""
        raw = self.meta.get("touches") or []
        return [x for x in (str(v).strip() for v in (raw if isinstance(raw, list) else [raw])) if x]

    @property
    def number(self) -> int:
        m = _ID.match(self.id)
        return int(m.group(1)) if m else 0

    def text(self) -> str:
        return render(self.meta, self.body)


class Board:
    def __init__(self, root: Path):
        self.root = root
        self.handoffs_dir = root / "handoffs"
        self.summary_path = root / "project-summary.md"

    def ensure(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.handoffs_dir.mkdir(exist_ok=True)

    def _load(self, path: Path) -> Ticket:
        meta, body = parse(path.read_text())
        return Ticket(path, meta, body)

    def tickets(self) -> list[Ticket]:
        out = []
        for path in sorted(self.root.glob("T-*.md")):
            try:
                out.append(self._load(path))
            except (ValueError, yaml.YAMLError):
                continue  # a half-saved or broken file; ignore until it parses
        return sorted(out, key=lambda t: t.number)

    def get(self, tid: str) -> Ticket:
        tid = normalize_id(tid)
        matches = sorted(self.root.glob(f"{tid}-*.md")) + sorted(self.root.glob(f"{tid}.md"))
        if not matches:
            raise KeyError(f"no ticket {tid}")
        return self._load(matches[0])

    def next_id(self) -> str:
        nums = [t.number for t in self.tickets()]
        return f"T-{(max(nums) + 1) if nums else 1:03d}"

    def create(self, title: str, body: str = "", **meta: Any) -> Ticket:
        self.ensure()
        tid = self.next_id()
        today = dt.date.today().isoformat()
        full = {
            "id": tid,
            "title": title,
            "status": meta.pop("status", "backlog"),
            "role": meta.pop("role", "auto"),
            "priority": meta.pop("priority", 3),
            "depends_on": meta.pop("depends_on", []),
            **({"ships_with": _as_list(meta.pop("ships_with"))} if meta.get("ships_with") else {}),
            "model": meta.pop("model", "auto"),
            "attempts": 0,
            "bounces": 0,
            "branch": None,
            "pr": None,
            "created": today,
            "updated": now_str(),
            **meta,
        }
        if not body.strip():
            body = f"## Goal\n{title}\n\n## Acceptance criteria\n- [ ] \n"
        body = body.rstrip() + "\n\n## Log\n"
        t = Ticket(self.root / f"{tid}-{slugify(title)}.md", full, "\n" + body.lstrip("\n"))
        t.path.write_text(t.text())
        return t

    def update(self, tid: str, log: str | None = None, **changes: Any) -> Ticket:
        """Re-read the ticket from disk (a human may have edited it), apply changes, save."""
        t = self.get(tid)
        for key, value in changes.items():
            if key == "status" and value not in STATUSES:
                raise ValueError(f"unknown status {value!r}")
            t.meta[key] = value
        t.meta["updated"] = now_str()
        if log:
            t.body = append_log(t.body, log)
        tmp = t.path.with_suffix(".md.tmp")
        tmp.write_text(t.text())
        tmp.replace(t.path)
        return t

    def add_handoff(self, tid: str, role: str, text: str) -> Path:
        folder = self.handoffs_dir / normalize_id(tid)
        folder.mkdir(parents=True, exist_ok=True)
        n = len(list(folder.glob("*.md"))) + 1
        path = folder / f"{n:02d}-{role}.md"
        path.write_text(text)
        return path

    def handoffs(self, tid: str) -> list[Path]:
        return sorted((self.handoffs_dir / normalize_id(tid)).glob("*.md"))


def normalize_id(tid: str) -> str:
    tid = tid.strip().upper()
    if tid.isdigit():
        return f"T-{int(tid):03d}"
    m = re.fullmatch(r"T-?(\d+)", tid)
    return f"T-{int(m.group(1)):03d}" if m else tid


def append_log(body: str, line: str) -> str:
    entry = f"- {now_str()} {line}"
    if "\n## Log" not in body and not body.startswith("## Log"):
        body = body.rstrip() + "\n\n## Log\n"
    return body.rstrip("\n") + "\n" + entry + "\n"
