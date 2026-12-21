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
    "split",  # split into children; done when they all are (never scheduled)
    "done",
    "needs_human",
    "paused",
)
KINDS = ("feature", "bug", "chore")  # `kind:` in front matter; missing or unknown reads as feature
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


def normalize_kind(raw: Any) -> str | None:
    """A valid ticket kind (case and spaces ignored), else None."""
    k = str(raw).strip().lower() if raw is not None else ""
    return k if k in KINDS else None


def _as_list(raw: Any) -> list[str]:
    """A front-matter list of ids (a bare value counts as a one-item list), blanks dropped."""
    return [x for x in (str(v).strip() for v in (raw if isinstance(raw, list) else [raw])) if x]


# libyaml's C parser reads ticket headers about 8x faster than the pure-Python one (same result); koi lists
# every ticket for most commands and each dashboard refresh, so this is most of their run time.
_FAST_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
_HEADS: dict[str, dict[str, Any] | Exception] = {}  # header text -> parsed meta, or the parse error
_HEADS_MAX = 20000


def _parse_head(head: str) -> dict[str, Any]:
    """The front matter of one ticket, cached by its exact text (never stale: other text, other key).
    Errors come from the pure-Python parser so broken-ticket messages and line numbers stay the same."""
    hit = _HEADS.get(head)
    if hit is None:
        try:
            meta = yaml.load(head, Loader=_FAST_LOADER) or {}
        except yaml.YAMLError:
            try:
                meta = yaml.safe_load(head) or {}
            except yaml.YAMLError as e:
                meta = e
        if not isinstance(meta, (dict, Exception)):
            meta = ValueError("ticket front matter must be a mapping")
        if isinstance(meta, dict):
            meta = {k: _plain(v) for k, v in meta.items()}
        if len(_HEADS) >= _HEADS_MAX:
            _HEADS.clear()
        _HEADS[head] = hit = meta
    if isinstance(hit, Exception):
        raise hit
    return _copy(hit)  # callers may change a ticket's meta; the cached one stays as parsed


def _copy(v: Any) -> Any:
    """A copy of parsed YAML (dicts, lists, scalars); 3x faster than copy.deepcopy for ticket headers."""
    if isinstance(v, dict):
        return {k: _copy(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_copy(x) for x in v]
    return v


def parse(text: str) -> tuple[dict[str, Any], str]:
    m = _FRONT.match(text)
    if not m:
        return {}, text
    return _parse_head(m.group(1)), m.group(2)


def render(meta: dict[str, Any], body: str) -> str:
    head = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True, width=1000).strip()
    return f"---\n{head}\n---\n{body if body.startswith(chr(10)) else chr(10) + body}"


def _kind_arg(value: Any) -> str:
    kind = normalize_kind(value)
    if kind is None:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}, not {value!r}")
    return kind


class BrokenTicketError(ValueError):
    """A ticket file whose header cannot be read; the message says which file, line and why."""


@dataclass
class BrokenTicket:
    path: Path
    error: str
    line: int | None = None

    HINT = "fix the header (quote titles that contain ': ')"

    @property
    def file(self) -> str:
        return self.path.name

    def describe(self) -> str:
        where = f", line {self.line}" if self.line else ""
        return f"broken: {self.file}{where}: {self.error}"


def _broken_from(path: Path, err: Exception) -> BrokenTicket:
    mark = getattr(err, "problem_mark", None)
    line = mark.line + 2 if mark is not None else None  # +1 for 1-based, +1 for the `---` line
    problem = getattr(err, "problem", None) or str(err)
    return BrokenTicket(path, " ".join(str(problem).split()), line)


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
    def kind(self) -> str:
        """feature | bug | chore; a missing or unknown value (old boards) reads as feature."""
        return normalize_kind(self.meta.get("kind")) or "feature"

    @property
    def requested_by(self) -> str | None:
        """`Name <email>` of whoever asked for the ticket; None on old tickets or when unknown."""
        v = self.meta.get("requested_by")
        return v.strip() if isinstance(v, str) and v.strip() else None

    @property
    def role(self) -> str:
        return str(self.meta.get("role") or "auto")

    @property
    def hotfix(self) -> bool:
        """True for a hotfix-lane ticket (branches from the release branch). Absent = False."""
        return bool(self.meta.get("hotfix"))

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
    def human_actions(self) -> list[dict]:
        """What agents asked a human to do (see `koi.human_actions`); empty for old tickets."""
        raw = self.meta.get("human_actions")
        return [a for a in raw if isinstance(a, dict)] if isinstance(raw, list) else []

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
    def __init__(self, root: Path, stages: Any = None):
        self.root = root
        # Valid statuses: the defaults plus every stage id of the project's workflow.
        self.statuses = tuple(STATUSES) + tuple(s for s in (stages or ()) if s not in STATUSES)
        self.handoffs_dir = root / "handoffs"
        self.summary_path = root / "project-summary.md"

    @classmethod
    def for_config(cls, cfg: Any) -> "Board":
        """The board of a project; its workflow's stage ids are valid statuses."""
        return cls(cfg.board_dir, stages=cfg.workflow.ids)

    def ensure(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.handoffs_dir.mkdir(exist_ok=True)

    def _load(self, path: Path) -> Ticket:
        meta, body = parse(path.read_text())
        return Ticket(path, meta, body)

    def broken(self) -> list[BrokenTicket]:
        """Ticket files whose header does not parse (they keep their number but are never scheduled)."""
        out = []
        for path in sorted(self.root.glob("T-*.md")):
            try:
                self._load(path)
            except (ValueError, yaml.YAMLError) as e:
                out.append(_broken_from(path, e))
            except OSError:
                continue
        return out

    def tickets(self) -> list[Ticket]:
        out = []
        for path in sorted(self.root.glob("T-*.md")):
            try:
                out.append(self._load(path))
            except (ValueError, yaml.YAMLError):
                continue  # a half-saved or broken file; ignore until it parses
        return sorted(out, key=lambda t: t.number)

    def children(self, parent_id: str, tickets: list[Ticket] | None = None) -> list[Ticket]:
        """Tickets whose `parent` is `parent_id`, in id order."""
        pid = normalize_id(parent_id)
        return [c for c in (tickets if tickets is not None else self.tickets())
                if str(c.meta.get("parent") or "") == pid]

    def split_summary(self, t: Ticket, tickets: list[Ticket] | None = None) -> str | None:
        """`split → T-122, T-123 (1 of 2 done)` for a ticket in status `split`, else None."""
        if t.status != "split":
            return None
        kids = self.children(t.id, tickets)
        if not kids:
            return "split, no parts found"
        done = sum(1 for c in kids if c.status in ("done", "dropped"))
        return f"split into {', '.join(c.id for c in kids)}, {done} of {len(kids)} done"

    def get(self, tid: str) -> Ticket:
        tid = normalize_id(tid)
        matches = sorted(self.root.glob(f"{tid}-*.md")) + sorted(self.root.glob(f"{tid}.md"))
        if not matches:
            raise KeyError(f"no ticket {tid}")
        try:
            return self._load(matches[0])
        except (ValueError, yaml.YAMLError) as e:
            raise BrokenTicketError(_broken_from(matches[0], e).describe()) from e

    @property
    def counter_path(self) -> Path:
        return self.root / ".next_id"

    def next_id(self) -> str:
        """One above every number ever used: file names, handoff folders and the counter, never headers.
        A broken (unparseable) file therefore still reserves its number."""
        nums = [0]
        for path in self.root.glob("T-*.md"):
            m = _ID.match(path.name)
            if m:
                nums.append(int(m.group(1)))
        if self.handoffs_dir.exists():
            for path in self.handoffs_dir.glob("T-*"):
                m = _ID.match(path.name)
                if m:
                    nums.append(int(m.group(1)))
        try:
            nums.append(int(self.counter_path.read_text().strip()))
        except (OSError, ValueError):
            pass
        return f"T-{max(nums) + 1:03d}"

    def _save_counter(self, tid: str) -> None:
        m = _ID.match(tid)
        if not m:
            return
        tmp = self.counter_path.with_name(".next_id.tmp")
        tmp.write_text(f"{int(m.group(1))}\n")
        tmp.replace(self.counter_path)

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
            "kind": _kind_arg(meta.pop("kind", "feature")),
            "depends_on": meta.pop("depends_on", []),
            **({"ships_with": _as_list(meta.pop("ships_with"))} if meta.get("ships_with") else {}),
            "model": meta.pop("model", "auto"),
            "attempts": 0,
            "bounces": 0,
            "branch": None,
            "pr": None,
            "created": today,
            "updated": now_str(),
            **({"hotfix": True} if meta.pop("hotfix", False) else {}),
            **meta,
        }
        if not body.strip():
            body = f"## Goal\n{title}\n\n## Acceptance criteria\n- [ ] \n"
        body = body.rstrip() + "\n\n## Log\n"
        t = Ticket(self.root / f"{tid}-{slugify(title)}.md", full, "\n" + body.lstrip("\n"))
        t.path.write_text(t.text())
        self._save_counter(tid)
        self._observed("created", t, {})
        return t

    observer = None  # optional callback(kind, ticket, changes); never allowed to break a board write

    def _observed(self, kind: str, t: "Ticket", changes: dict) -> None:
        if self.observer is not None:
            try:
                self.observer(kind, t, changes)
            except Exception:  # noqa: BLE001
                pass

    def update(self, tid: str, log: str | None = None, **changes: Any) -> Ticket:
        """Re-read the ticket from disk (a human may have edited it), apply changes, save."""
        t = self.get(tid)
        for key, value in changes.items():
            if key == "status" and value not in self.statuses:
                raise ValueError(f"unknown status {value!r}")
            if key == "kind":
                value = _kind_arg(value)
            t.meta[key] = value
        t.meta["updated"] = now_str()
        if log:
            t.body = append_log(t.body, log)
        tmp = t.path.with_suffix(".md.tmp")
        tmp.write_text(t.text())
        tmp.replace(t.path)
        self._observed("updated", t, {**changes, **({"log": log} if log else {})})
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
