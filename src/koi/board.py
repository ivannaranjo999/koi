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

from koi import frontmatter, ticket_ids
from koi.broken_tickets import BrokenTicket, BrokenTicketError, broken_from, check_identity
from koi.ticket_ids import normalize_id, spellings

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
    "dropped",  # will not be done (`koi drop`): nothing was built (`koi.dropped`)
)
CLOSED = ("done", "dropped")  # statuses of a ticket nobody works on any more
KINDS = ("feature", "bug", "chore")  # `kind:` in front matter; missing or unknown reads as feature
OWNED = ("status", "attempts", "bounces", "conflicts", "branch", "pr", "return_to", "updated",
         "started_from", "integrated", "conflict_with_base", "human_status", "closed_at")
HUMAN_STATUS = "human_status"  # the status a person set last (`koi.person_stop`); any other status change drops it

_FRONT = re.compile(r"\A---\n(.*?)\n---\n?(.*)\Z", re.S)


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


def parse(text: str) -> tuple[dict[str, Any], str]:
    m = _FRONT.match(text)
    if not m:
        return {}, text
    return frontmatter.parse_head(m.group(1), _plain), m.group(2)


def render(meta: dict[str, Any], body: str) -> str:
    head = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True, width=1000).strip()
    return f"---\n{head}\n---\n{body if body.startswith(chr(10)) else chr(10) + body}"


def _kind_arg(value: Any) -> str:
    kind = normalize_kind(value)
    if kind is None:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}, not {value!r}")
    return kind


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
    def origin(self) -> str:
        """The stage whose rules apply: `backlog` for a ticket shown in Building because a coding role started on
        it from Ideas (`started_from`, set by `start_run`), else its status (also after a hand edit of the status)."""
        return str(self.meta.get("started_from") or self.status) if self.status == "in_progress" else self.status

    @property
    def closed_at(self) -> str:
        """When it became done or dropped (host time, like `updated`). Tickets closed before koi kept the date, or by
        a hand edit, only have the last change."""
        return str(self.meta.get("closed_at") or self.meta.get("updated") or "")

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
        return ticket_ids.number(self.id)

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
        """The ticket in a file. The file name decides how its id is written (`id: T-3` in T-003-x.md is T-003)."""
        text = path.read_text()
        meta, body = parse(text)
        raw = str(meta.get("id") or "")
        meta["id"] = check_identity(path, bool(_FRONT.match(text)), spellings(raw) if raw else [])
        return Ticket(path, meta, body)

    def _files(self, tid: str) -> list[Path]:
        return [p for way in spellings(tid) for name in (f"{way}-*.md", f"{way}.md") for p in sorted(self.root.glob(name))]

    def resolve(self, tid: str) -> str:
        """The id a ticket really has, from any spelling: `3`, `T-3` and `T-003` all find T-003-x.md or T-3-x.md.
        Without such a file, the normalized text."""
        if len(spellings(tid)) == 1:
            return spellings(tid)[0]  # three digits or more: only one way to write it
        files = self._files(tid)
        for path in files:  # a broken file never hides a good one
            try:
                return self._load(path).id
            except (ValueError, yaml.YAMLError):
                pass
        return ticket_ids.ID.match(files[0].name).group(0) if files else normalize_id(tid)

    def _scan(self) -> tuple[list[Ticket], list[BrokenTicket]]:
        """Every ticket file, as one ticket per number and the files koi cannot use.
        Name order is the order `get` tries, so a listed ticket is the one `get` returns."""
        good: dict[int, Ticket] = {}
        bad: list[BrokenTicket] = []
        for path in sorted(self.root.glob("T-*.md")):
            try:
                t = self._load(path)
            except (ValueError, yaml.YAMLError) as e:
                bad.append(broken_from(path, e))
                continue
            except OSError:
                continue
            if good.setdefault(t.number, t) is not t:
                bad.append(BrokenTicket(path, "second file for the same ticket number"))
        for b in bad:
            if t := good.get(ticket_ids.number(b.file)):
                b.shares_number_with(t.id, t.path.name)
        known = {n: t.id for n, t in good.items()}
        for t in good.values():
            ticket_ids.link_refs(t.meta, lambda tid: known.get(ticket_ids.number(tid)) or self.resolve(tid))
        return sorted(good.values(), key=lambda t: t.number), bad

    def broken(self) -> list[BrokenTicket]:
        """Files koi skips: unreadable header, no header or id, an id that is not the file's, or a second file
        for a number. They keep their number but are never listed or scheduled."""
        return self._scan()[1]

    def tickets(self) -> list[Ticket]:
        return self._scan()[0]

    def children(self, parent_id: str, tickets: list[Ticket] | None = None) -> list[Ticket]:
        """Tickets whose `parent` is `parent_id`, in id order."""
        pid = self.resolve(parent_id)
        return [c for c in (tickets if tickets is not None else self.tickets())
                if str(c.meta.get("parent") or "") == pid]

    def split_summary(self, t: Ticket, tickets: list[Ticket] | None = None) -> str | None:
        """`split into T-122, T-123, 1 of 2 done` for a ticket in status `split`, else None."""
        if t.status != "split":
            return None
        kids = self.children(t.id, tickets)
        if not kids:
            return "split, no parts found"
        from koi.split_groups import done_text  # lazy: it imports this module
        return f"split into {', '.join(c.id for c in kids)}, {done_text(kids)}"

    def get(self, tid: str) -> Ticket:
        matches = self._files(tid)
        if not matches:
            raise KeyError(f"no ticket {normalize_id(tid)}")
        first: BrokenTicketError | None = None
        for path in matches:  # a broken file never hides a good one with the same number
            try:
                t = self._load(path)
                ticket_ids.link_refs(t.meta, self.resolve)
                return t
            except (ValueError, yaml.YAMLError) as e:
                first = first or BrokenTicketError(broken_from(path, e))
        raise first

    @property
    def counter_path(self) -> Path:
        return self.root / ".next_id"

    def next_id(self) -> str:
        """One above every number ever used: file names, handoff folders and the counter, never headers.
        A broken (unparseable) file therefore still reserves its number."""
        names = [*self.root.glob("T-*.md"), *self.handoffs_dir.glob("T-*")]
        nums = [0, *(ticket_ids.number(path.name) for path in names)]
        try:
            nums.append(int(self.counter_path.read_text().strip()))
        except (OSError, ValueError):
            pass
        return ticket_ids.format_id(max(nums) + 1)

    def _save_counter(self, tid: str) -> None:
        tmp = self.counter_path.with_name(".next_id.tmp")
        tmp.write_text(f"{ticket_ids.number(tid)}\n")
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
        self._write(t)
        self._save_counter(tid)
        self._observed("created", t, {})
        return t

    keep_status = None  # optional callback(ticket) -> True: koi must not move it now (see `Engine._holding_person`)
    handoff_twin = None  # optional callback(tid, role, text) -> the same handoff, when koi wrote it before it was killed
    observer = None  # optional callback(kind, ticket, changes); never allowed to break a board write

    def _observed(self, kind: str, t: "Ticket", changes: dict) -> None:
        if self.observer is not None:
            try:
                self.observer(kind, t, changes)
            except Exception:  # noqa: BLE001
                pass

    @staticmethod
    def _write(t: Ticket) -> None:
        """Replace the file in one step, so a reader never sees it empty or half written."""
        tmp = t.path.with_suffix(".md.tmp")
        tmp.write_text(t.text())
        tmp.replace(t.path)

    def update(self, tid: str, log: str | None = None, **changes: Any) -> Ticket:
        """Re-read the ticket from disk (a human may have edited it), apply changes, save."""
        t = self.get(tid)
        if changes.get("status", "done") != "done" and self.keep_status is not None and self.keep_status(t):
            changes = {k: v for k, v in changes.items() if k not in ("status", "return_to", "started_from")}
        if "status" in changes:  # both are only true until the ticket is moved again
            t.meta.pop("started_from", None)
            t.meta.pop(HUMAN_STATUS, None)
        was_closed = t.status in CLOSED
        for key, value in changes.items():
            if key == "status" and value not in self.statuses:
                raise ValueError(f"unknown status {value!r}")
            if key == "kind":
                value = _kind_arg(value)
            t.meta[key] = value
        t.meta["updated"] = now_str()
        if t.status not in CLOSED:
            t.meta.pop("closed_at", None)
        elif not was_closed:  # later edits of a closed ticket keep the date
            t.meta["closed_at"] = t.meta["updated"]
        if log:
            t.body = append_log(t.body, log)
        self._write(t)
        self._observed("updated", t, {**changes, **({"log": log} if log else {})})
        return t

    def set_body(self, tid: str, body: str, log: str | None = None) -> Ticket:
        """Replace the ticket body (re-read from disk first), optionally add a log line, save."""
        t = self.get(tid)
        t.body = append_log(body, log) if log else body
        t.meta["updated"] = now_str()
        self._write(t)
        self._observed("updated", t, {"body": True})
        return t

    def add_handoff(self, tid: str, role: str, text: str) -> Path:
        if self.handoff_twin is not None and (twin := self.handoff_twin(tid, role, text)):
            return twin
        folder = self.handoffs_dir / self.resolve(tid)
        folder.mkdir(parents=True, exist_ok=True)
        n = len(list(folder.glob("*.md"))) + 1
        path = folder / f"{n:02d}-{role}.md"
        path.write_text(text)
        return path

    def handoffs(self, tid: str) -> list[Path]:
        return sorted((self.handoffs_dir / self.resolve(tid)).glob("*.md"))


def append_log(body: str, line: str) -> str:
    entry = f"- {now_str()} {line}"
    if "\n## Log" not in body and not body.startswith("## Log"):
        body = body.rstrip() + "\n\n## Log\n"
    return body.rstrip("\n") + "\n" + entry + "\n"
