"""A run's stream.jsonl as a feed people can read: what the agent says, thinks and did in plain sentences, and the phase.

No AI. One source for the live view of the dashboard and `koi logs`; `koi.transcript` keeps the raw view. Reads the
events of Claude Code, of Codex, of the Copilot CLI (`koi.feed_copilot`) and of the Gemini CLI (`koi.feed_gemini`). The
file may still grow, and unknown events are skipped.
"""

from __future__ import annotations

import datetime as dt
import json
import shlex
import textwrap
from dataclasses import dataclass, field
from pathlib import Path

from koi import feed_copilot, feed_gemini, feed_words, streamfile, textfmt
from koi.feed_words import Action, as_dict

SAY_MAX = 4000
THINK_MAX = 160  # the one line of a thought; the rest is in its details and `koi logs RUN --full`
RECENT = 6  # actions that decide the phase
PHASES = {"ticket": "Reading the ticket", "explore": "Exploring the code", "edit": "Editing", "test": "Running tests",
          "fix": "Fixing failures", "commit": "Committing", "handoff": "Writing the handoff"}


@dataclass
class Item:
    id: int  # line of the event in the file: stays the same while the file grows
    kind: str  # say | think | act | end
    text: str = ""
    error: bool = False
    why: str = ""
    action: Action | None = None

    def row(self) -> dict:
        a = self.action
        if self.kind == "think":
            line = feed_words.clip(self.text, THINK_MAX)
            return {"id": self.id, "kind": "think", "text": f"Thinking: {line}", "error": False, "why": "",
                    "pending": False, "details": [_capped(self.text)] if line != self.text else []}
        if not a:
            return {"id": self.id, "kind": self.kind, "text": self.text, "error": self.error, "why": self.why,
                    "pending": False, "details": []}
        return {"id": self.id, "kind": "act", "text": feed_words.sentence(a), "error": a.error, "why": a.why,
                "pending": a.pending, "details": a.raw}


@dataclass
class Feed:
    items: list[Item] = field(default_factory=list)
    phase: str = "Starting"
    tokens: int = 0  # what Claude read and wrote so far, as far as the stream says
    actions: list[Action] = field(default_factory=list)  # every call of the main agent, before neighbours are grouped
    turns: int = 0  # 0 = the tool does not say
    context: int = 0  # what the newest message read and wrote; 0 = the tool does not say
    missing: str = ""  # why an ended run has nothing to show (its transcript is gone)


def _capped(text: str) -> str:
    return text if len(text) <= SAY_MAX else text[:SAY_MAX] + "..."


class _Reader:
    def __init__(self, role: str = "") -> None:
        self.role = role
        self.refused: set[str] = set()  # calls Claude did not run: it says so in an event before the answer
        self.items: list[Item] = []
        self.calls: dict[str, Action] = {}
        self.usage: dict[str, int] = {}
        self.messages: set[str] = set()  # Claude's: one per turn
        self.turns = 0  # Claude's own count, told at the end
        self.context = 0

    def say(self, at: int, text: object) -> None:
        text = str(text or "").strip()
        if text:
            self.items.append(Item(at, "say", _capped(text)))

    def think(self, at: int, text: object) -> None:
        """What the agent thought before it acted; the tool may leave the text out, then there is nothing to show."""
        text = str(text or "").strip()
        if text:
            self.items.append(Item(at, "think", text))

    def call(self, at: int, key: object, name: str, args: object) -> None:
        action = feed_words.start(name, args)
        self.calls[str(key)] = action
        self.items.append(Item(at, "act", action=action))

    def answer(self, key: object, content: object, is_error: bool, extra: object = None) -> None:
        action = self.calls.get(str(key))
        if action:
            feed_words.finish(action, content, is_error, extra, refused=str(key) in self.refused, role=self.role)

    def end(self, at: int, ok: bool, text: str, why: object = "") -> None:
        self.items.append(Item(at, "end", text, not ok, "" if ok else feed_words.clip(why or "no reason given", 300)))

    def claude(self, at: int, ev: dict) -> None:
        kind, message = ev.get("type"), as_dict(ev.get("message"))
        if ev.get("parent_tool_use_id"):
            return  # a helper agent's own steps: its call is the line
        content = message.get("content")
        blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
        if kind == "assistant":
            usage = as_dict(message.get("usage"))
            key = str(message.get("id") or at)
            self.messages.add(key)
            self.usage[key] = sum(
                v for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
                if isinstance(v := usage.get(k), int))
            self.context = self.usage[key] or self.context
            for b in blocks:
                if b.get("type") == "text":
                    self.say(at, b.get("text"))
                elif b.get("type") == "thinking":
                    self.think(at, b.get("thinking"))
                elif b.get("type") == "tool_use":
                    self.call(at, b.get("id"), str(b.get("name") or ""), b.get("input"))
        elif kind == "user":
            for b in blocks:
                if b.get("type") == "tool_result":
                    self.answer(b.get("tool_use_id"), b.get("content"), bool(b.get("is_error")), ev.get("tool_use_result"))
        elif kind == "system" and ev.get("subtype") == "permission_denied":
            self.refused.add(str(ev.get("tool_use_id")))
        elif kind == "result":
            ok = ev.get("subtype") == "success" and not ev.get("is_error")
            turns, cost = ev.get("num_turns") or 0, textfmt.usd(ev.get("total_cost_usd"))
            self.turns = turns if isinstance(turns, int) else 0
            self.end(at, ok, f"{'Finished' if ok else 'Stopped'} after {turns} turns, {cost}",
                     ev.get("result") or str(ev.get("subtype") or "").replace("_", " "))

    def codex(self, at: int, ev: dict) -> None:
        kind, item = ev.get("type"), as_dict(ev.get("item"))
        if kind == "turn.completed":
            usage = as_dict(ev.get("usage"))
            self.usage[str(at)] = sum(v for k in ("input_tokens", "output_tokens") if isinstance(v := usage.get(k), int))
            return self.end(at, True, "Finished")
        if kind in ("turn.failed", "error"):
            error = ev.get("error") or ev.get("message")
            return self.end(at, False, "Stopped", as_dict(error).get("message") or error)
        what, key, done = item.get("type"), item.get("id") or at, kind == "item.completed"
        if what == "agent_message":
            return self.say(at, item.get("text")) if done else None
        if what == "reasoning":
            return self.think(at, item.get("text")) if done else None
        failed = item.get("status") == "failed" or bool(item.get("error"))
        if str(key) not in self.calls:
            if what == "command_execution":
                self.call(at, key, "Bash", {"command": _unwrap(str(item.get("command") or ""))})
            elif what == "file_change":
                changes = item.get("changes") if isinstance(item.get("changes"), list) else []
                paths = [str(as_dict(c).get("path") or "a file") for c in changes] or ["a file"]
                self.call(at, key, "Edit", {"file_path": paths[0]})
                action = self.calls[str(key)]
                action.targets, action.added, action.removed, action.raw = paths, None, None, ["\n".join(paths)]
                action.phase = feed_words.phase_of("edit", paths)
            elif what == "mcp_tool_call":
                self.call(at, key, f"mcp__{item.get('server')}__{item.get('tool')}", item.get("arguments"))
            elif what == "web_search":
                self.call(at, key, "WebSearch", {"query": item.get("query")})
        if done:
            code = item.get("exit_code")
            self.answer(key, item.get("aggregated_output") or as_dict(item.get("error")).get("message") or "",
                        failed or (isinstance(code, int) and code != 0))


def _unwrap(command: str) -> str:
    """Codex reports `/bin/bash -lc '<command>'`."""
    try:
        words = shlex.split(command)
    except ValueError:
        return command
    return words[2] if len(words) == 3 and words[0].endswith("sh") and words[1] in ("-lc", "-c") else command


def _grouped(items: list[Item]) -> list[Item]:
    out: list[Item] = []
    for item in items:
        a, last = item.action, out[-1].action if out else None
        if (a and last and a.kind == last.kind and a.kind in feed_words.GROUPS and a.phase == last.phase
                and not (a.error or a.pending or a.note or last.error or last.pending or last.note)):
            out[-1] = Item(out[-1].id, "act", action=feed_words.merge(last, a))
        else:
            out.append(item)
    return out


def _phase(actions: list[Action]) -> str:
    """The phase guessed from the latest actions: a test, edit, commit or handoff says it at once, else what most of them were."""
    told = [a for a in actions if a.phase]
    if not told:
        return "Working" if actions else "Starting"
    tests = [a for a in told if a.kind == "test" and not a.pending and not a.refused]
    broken = bool(tests) and tests[-1].error
    last = told[-1].phase
    if last == "test":
        return PHASES["fix" if broken and not told[-1].pending else "test"]
    if last in ("commit", "handoff"):
        return PHASES[last]
    score: dict[str, int] = {}
    for a in told[-RECENT:]:
        if a.phase in ("ticket", "explore", "edit"):
            score[a.phase] = score.get(a.phase, 0) + (2 if a.phase == "edit" else 1)
    best = last if last == "edit" else max(score, key=lambda p: (score[p], p == last))
    return PHASES["fix" if broken and best != "ticket" else best]


def read(path: Path, running: bool = True, role: str = "") -> Feed:
    """The feed of a stream.jsonl; empty when the file is not there yet. In a run that ended no call is still open.
    `role`: who the run is, for the line of a refused call."""
    reader = _Reader(role)
    gemini: feed_gemini.GeminiFeed | None = None  # set by its first event: the rest of the file is Gemini's too
    try:
        lines = streamfile.lines(path)
    except OSError:
        return Feed(missing="" if running else streamfile.missing(path))
    for at, raw in enumerate(lines):
        try:
            ev = json.loads(raw)
        except ValueError:
            continue  # the last line may be half written
        if not isinstance(ev, dict):
            continue
        if gemini is None and feed_gemini.is_event(ev):
            gemini = feed_gemini.GeminiFeed(reader)
        if gemini:
            gemini.read(at, ev)
        elif feed_copilot.is_event(ev):
            feed_copilot.read(reader, at, ev)
        else:
            (reader.codex if "." in str(ev.get("type")) or ev.get("type") == "error" else reader.claude)(at, ev)
    actions = [i.action for i in reader.items if i.action]
    if not running:
        for a in actions:
            a.pending = False
    return Feed(_grouped(reader.items), _phase(actions), sum(reader.usage.values()), actions,
                reader.turns or len(reader.messages), reader.context)


def elapsed(started: str | None, ended: str | None, now: dt.datetime | None = None) -> str:
    """How long a run took, or takes so far: `40 s`, `12 min`, `1 h 05 min`."""
    try:
        begin = dt.datetime.fromisoformat(str(started))
        end = dt.datetime.fromisoformat(ended) if ended else now or dt.datetime.now(dt.timezone.utc)
        seconds = max(0, int((end - begin).total_seconds()))
    except (TypeError, ValueError):
        return "-"
    return textfmt.duration(seconds)


def summary(run, feed: Feed, now: dt.datetime | None = None) -> dict:
    """The header of a run: its phase and (label, value) facts. `run` is a row of the store."""
    running = run["status"] == "running"
    phase = feed.phase if running else {"finished": "Finished", "interrupted": "Interrupted"}.get(run["status"], "Failed")
    model = run["model"] or "-"
    if run["effort"] and run["effort"] != "default":
        model += f", {run['effort']} effort"
    # the agent tool tells the cost only at its end, and koi has no price list to guess from
    cost = textfmt.usd(run["cost_usd"]) if run["cost_usd"] or not running else "known when it ends"
    facts = [("Ticket", run["ticket_id"]), ("Role", run["role"]), ("Model", model),
             ("Time", elapsed(run["started_at"], run["ended_at"], now)), ("Cost", cost)]
    if feed.tokens:
        facts.append(("Tokens", textfmt.human(feed.tokens)))
    return {"phase": phase, "facts": facts}


def note(feed: Feed, run_id: int, earlier: int = 0) -> str:
    """What to say about the lines that are not shown: there are none yet, or `earlier` ones were left out."""
    if not feed.items:
        return feed.missing or "Nothing to show yet."
    if not earlier:
        return ""
    lines = "1 earlier line is" if earlier == 1 else f"{earlier} earlier lines are"
    return f"{lines} not shown here; koi logs {run_id} prints all."


def render(feed: Feed, run_id: int, full: bool = False) -> str:
    """The feed for a terminal: the agent's words from the margin, its steps and thoughts below them, `!` before what went
    wrong. `full` prints whole thoughts instead of one shortened line each."""
    if not feed.items:
        return note(feed, run_id)
    width, out = max(40, textfmt.width()), []
    for item in feed.items:
        row = item.row()
        text = textfmt.plain(row["text"])
        if item.kind == "say":
            out += ["", *(w for line in text.splitlines() for w in textwrap.wrap(line, width) or [""])]
            out.append("")
            continue
        if item.kind == "think" and full:
            out += ["  Thinking:", *(w for line in textfmt.plain(item.text).splitlines()
                                     for w in textwrap.wrap(line, width, initial_indent="    ", subsequent_indent="    ") or [""])]
            continue
        if item.kind == "end":
            out.append("")
        mark = "" if item.kind == "end" else "  ! " if row["error"] else "  "
        why = f" - {textfmt.plain(row['why'])}" if row["why"] else ""
        out += textwrap.wrap(f"{mark}{text}{why}" + (" ..." if row["pending"] else ""), width, subsequent_indent="    ")
    lines = [x.rstrip() for x in out]
    return "\n".join(x for i, x in enumerate(lines) if x or (i and lines[i - 1])).strip("\n")
