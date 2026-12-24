"""`koi show T-x`: the short card of docs/glance.md (T-488): where the ticket is, why it waits, what to do. The whole
ticket is `views/ticket.py` (`--full`), the full reason `views/why.py` (`koi why`)."""
from __future__ import annotations

import textwrap
from dataclasses import dataclass, field

from koi import activities, dropped, glance, needs, paths, pause, proof, queue, times, workflow
from koi.board import CLOSED
from koi.textfmt import clip, plain, symbols, usd, width
from koi.workflow import NEEDS_HUMAN

WIDE = 100  # from this width on the card also names priority, kind, risk and the title of the ticket it waits for
GAP = "   "
_PERSON_WORDS = {"gate": "you: OK", "question": "you: answer"}  # any other need: "you"
_LEADS = ("when ", "at ", "after ", "until ", "once ")


@dataclass
class State:
    """What a ticket does now. `kind`: done | dropped | split | paused | you | running | stopped | next | waits | new."""
    kind: str
    symbol: str  # a name in glance.SYMBOLS
    word: str
    reasons: list[dict] = field(default_factory=list)  # queue reasons, the main one first
    needs: list[needs.Need] = field(default_factory=list)  # what the person can do, what holds the ticket first


def state(cfg, store, board, t, snap: dict | None, alive: bool) -> State:
    """The one answer to "what does this ticket do now" for the card and `koi why`. What runs comes only from the
    `running` list of the queue snapshot, as everywhere in the CLI (T-441)."""
    mine = sorted(needs.ticket_items(cfg, store, [t]), key=lambda n: not n.waits)
    if t.status == "done":
        return State("done", "ok", "done", needs=mine)
    if t.status == "dropped":
        return State("dropped", "off", "dropped")
    if t.status == "split":
        kids = board.children(t.id)
        done = sum(1 for c in kids if c.status in CLOSED)
        return State("split", "waits", f"its parts, {done} of {len(kids)} done" if kids else "split, no parts found",
                     needs=mine)
    place, entry = queue.entry(snap, t.id)
    reasons = [r for r in entry.get("reasons") or [] if isinstance(r, dict) and _still_true(r, t)]
    agent = place == "running" and activities.is_ai(entry)
    if place == "running" and (alive or agent):  # without koi only an agent's run goes on; other work ended with it
        word = f"running {entry.get('role') or ''}".strip() if agent else str(entry.get("doing") or "running")
        return State("running", "now", word, reasons, mine)
    if t.status == "paused":
        return State("paused", "off", "paused", needs=mine)
    if mine and mine[0].waits:
        n = mine[0]
        asks = n.kind == "hold" and needs.wants_answer(n.raw.get("reason") or "")
        return State("you", "you", "you: answer" if asks else _PERSON_WORDS.get(n.kind, "you"), reasons, mine)
    if t.status == NEEDS_HUMAN:  # answered: nothing is listed any more, koi acts at its next tick
        return State("new", "waits", "answered", needs=mine)
    if not reasons and place != "next" and (everyone := queue.global_reason(snap)):
        reasons = [everyone]
    if not alive:
        return State("stopped", "off", "koi is stopped", reasons, mine)
    if reasons:
        word = glance.word(str(reasons[0].get("code") or ""), reasons[0])
        return State("waits", "you" if word.startswith("you") else "waits", word, reasons, mine)
    if place == "next":
        return State("next", "waits", f"next {entry.get('rank') or ''}".strip(), needs=mine)
    return State("new", "waits", "no reason yet", needs=mine)


def _still_true(reason: dict, t) -> bool:
    """False for a reason about a status the ticket has left, or an OK it already has, since koi last looked."""
    code = str(reason.get("code") or "")
    if code == "approval":
        return bool(needs.gates.open_gate(t))
    return not code.startswith("status:") or code == f"status:{t.status}"


# ---------------------------------------------------------------- the stage line
def stage_word(stage: workflow.Stage) -> str:
    return glance.STAGE_WORDS.get(stage.id) or clip(workflow.lane_label(stage.id, workflow.Workflow([stage])), 20)


def _position(t, wf: workflow.Workflow) -> str | None:
    """The stage a ticket is in, also while a person or a pause holds it; "done" behind the last one."""
    at = t.status
    if at in (NEEDS_HUMAN, "paused"):
        at = t.meta.get("return_to") or "planned"
    if at == "split":  # planned; its parts are being built
        at = "planned" if wf.get("planned") else wf.stages[0].on_pass if wf.stages else None
    for _ in wf.stages:  # a stage where nothing happens counts as the one it leads to
        stage = wf.get(at)
        if stage is None or stage.kind != "automatic" or at == workflow.END:
            break
        at = stage.on_pass
    return at


def stages(t, wf: workflow.Workflow) -> tuple[list[str], int | None]:
    """The words of the ticket's stages and the index of the current one (behind the last = done, None = in none)."""
    at = _position(t, wf)
    way = workflow.reachable(wf, wf.ids[:1])
    shown = [s for s in wf.stages if s.kind != "automatic" and s.id != workflow.END and (s.id in way or s.id == at)]
    words = [stage_word(s) for s in shown]
    if at == workflow.END:
        return words, len(words)
    ids = [s.id for s in shown]
    if at in ids:
        return words, ids.index(at)
    if t.status == "dropped" or at is None or t.status in (NEEDS_HUMAN, "paused", "split"):
        return words, None
    return [*words, clip(at.replace("_", " "), 20)], len(words)  # a stage the workflow does not have any more


def stage_line(t, wf: workflow.Workflow, limit: int, unicode: bool) -> str:
    """`+ plan   > build   review   test`, on one line: a long workflow is cut around the current stage."""
    words, now = stages(t, wf)
    cells = [w if now is None or i > now else f"{glance.symbol('ok' if i < now else 'now', unicode)} {w}"
             for i, w in enumerate(words)]
    lo, hi, keep = 0, len(cells), min(now or 0, max(len(cells) - 1, 0))

    def line() -> str:
        return GAP.join((["..."] if lo else []) + cells[lo:hi] + (["..."] if hi < len(cells) else []))

    while len(line()) > limit and hi - lo > 1:
        if keep - lo >= hi - 1 - keep:
            lo += 1
        else:
            hi -= 1
    return line()


# ---------------------------------------------------------------- the rows
def _blocker(cfg, store, board, st: State, snap, alive: bool, room: int, unicode: bool) -> str:
    """`T-034 (review > running)`: the one ticket that is waited for and what it does; "" when it is not just one."""
    if st.kind != "waits" or st.symbol != "waits":
        return ""
    try:
        other = board.get(st.word) if st.word.startswith("T-") and " " not in st.word else None
    except (KeyError, ValueError):
        return ""
    if other is None:
        return ""
    words, now = stages(other, cfg.workflow)
    its = state(cfg, store, board, other, snap, alive)
    word = "running" if its.kind == "running" else its.word
    where = f"{words[now]} " if now is not None and now < len(words) else ""
    does = f"({where}{glance.symbol(its.symbol, unicode)} {word})"
    left = room - len(other.id) - len(does) - 4
    title = f"  {clip(plain(other.title), left)} " if width() >= WIDE and left >= 20 else " "
    return f"{other.id}{title}{does}"


def when_clears(reason: dict) -> str:
    """A reason's `clears_when` as the end of a sentence: `when T-034 is done`, `at 02:59`."""
    text = " ".join(plain(str(reason.get("clears_when") or "")).split())
    if not text or text.startswith(_LEADS):
        return text
    return f"at {text}" if text.startswith("the next ") else f"when {text}"


def next_step(t, st: State, store, alive: bool = True) -> str:
    """What happens next: a command when a person is needed, else when the ticket goes on by itself."""
    if st.kind == "dropped":
        return f"nothing (koi undrop {t.id} puts it back)"
    if st.kind == "paused":
        return f"koi resume {t.id}"
    if st.needs:
        return st.needs[0].command
    if st.kind in ("done", "split"):
        return ""
    if st.kind == "running":
        return "goes on by itself" if alive else "koi up -d"
    if st.kind == "stopped":
        return "koi up -d"
    if st.kind == "new":
        return "koi looks at it at its next tick"
    if st.kind == "next":
        return "starts by itself when an agent is free"
    code = str(st.reasons[0].get("code") or "")
    if code == "paused":
        return "koi resume" if (pause.pause_state(store) or {}).get("by") == "you" else "koi looks again at its next tick"
    if code == "no_branch":
        return f"koi retry {t.id} --to in_progress"
    if code == "auto_merge_off":
        return f"merge its branch, then: koi done {t.id}"
    verb = "goes on" if code.startswith("check_") or st.reasons[0].get("blocks") == "merge" else "starts"
    return f"{verb} by itself {when_clears(st.reasons[0])}".rstrip()


def proof_word(cfg, store, t) -> str:
    """`missing` or `broken` when the proof of the last coding round is not there; "" when there is nothing to say."""
    dest = paths.proofs_dir(cfg.name) / t.id
    runs = proof.index(dest)
    if (t.meta.get("proof") and not runs) or any(not (dest / str(f["stored"])).is_file() for r in runs[:1] for f in r["files"]):
        return "broken"
    last = next((d for d in store.decisions(t.id, 200) if d.get("kind") == "proof"), {})
    return "missing" if last.get("choice") == "missing" else ""


def _title(t, limit: int) -> str:
    facts = f"P{t.priority} {t.kind}, {t.meta.get('risk') or 'normal'} risk" if limit >= WIDE else ""
    left = f"{t.id}  {clip(t.title, limit - len(t.id) - 2 - (len(facts) + 2 if facts else 0))}"
    return f"{left}{facts.rjust(limit - len(left))}" if facts else left


def render(cfg, board, store, tid: str, alive: bool = True) -> str:
    t, snap, limit, unicode = board.get(tid), queue.load(store), width(), symbols()
    st = state(cfg, store, board, t, snap, alive)
    room = limit - 9
    word = (_blocker(cfg, store, board, st, snap, alive, room, unicode)
            or clip((f"{glance.symbol(st.symbol, unicode)} " if st.symbol != "waits" else "") + st.word, room))
    todo = next_step(t, st, store, alive)
    more = f"  (+{len(st.needs) - 1} more: koi todo)" if len(st.needs) > 1 and st.kind != "paused" else ""
    bad = proof_word(cfg, store, t)
    runs = len(store.runs(t.id, 1000))
    rows = [("now" if st.kind in ("running", "done", "dropped") else "waits", word),
            ("why", " ".join(str(t.meta.get(dropped.REASON) or "").split()) if st.kind == "dropped" else ""),
            ("cost", f"{usd(store.cost_for_ticket(t.id))}{GAP}{runs} run{'' if runs == 1 else 's'}"),
            ("proof", f"{glance.symbol('failed', unicode)} {bad}" if bad else ""),
            ("next", todo + (more if len(todo) + len(more) <= room else ""))]
    out = [_title(t, limit), "", stage_line(t, cfg.workflow, limit, unicode)]
    for name, text in rows:  # a command is wrapped, never cut: it is there to be copied
        lines = [text] if 0 < len(text) <= room else textwrap.wrap(text, room, break_long_words=False, break_on_hyphens=False)
        out += [f"{name if i == 0 else '':<9}{ln}" for i, ln in enumerate(lines)]
    return times.localize("\n".join([*out, "", f"all of it: koi show {t.id} --full{GAP}reason: koi why {t.id}"]))
