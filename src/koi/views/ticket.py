"""`koi describe T-3`: one ticket like `kubectl describe` (Key: value, the body, then DECISIONS, RUNS and TIME tables)."""
from __future__ import annotations

import json
import re

from koi import gates, gitops, needs, paths, proof, risk, sent_back, ticket_times, times
from koi.board import BrokenTicketError
from koi.effort import flag as effort_flag
from koi.textfmt import _wrap, duration, human, kv, plain, section, table, usd, when, width

PRIORITY = {1: "urgent", 2: "high", 3: "normal", 4: "low", 5: "someday"}


def _effort(run) -> str:
    level = effort_flag(run["effort"])
    return f", {level} effort" if level else ""


def _list(v) -> str:
    v = v if isinstance(v, list) else ([v] if v else [])
    return ", ".join(str(x) for x in v) or "-"


def decisions_table(rows, ticket: bool = False) -> str:
    """TIME [TICKET] KIND CHOICE REASON; a merge decision's timing is added to its reason."""
    from koi.ops_status import merge_timing_text

    out = []
    for d in rows:
        reason = plain(str(d.get("reason") or ""))
        if mt := merge_timing_text(d):
            reason += f" ({mt[0].lower()}{mt[1:]})"
        row = [when(d.get("ts")), d.get("kind", ""), plain(str(d.get("choice", ""))), reason]
        if ticket:
            row.insert(1, d.get("ticket_id") or "-")
        out.append(row)
    heads = ["TIME", "KIND", "CHOICE", "REASON"]
    if ticket:
        heads.insert(1, "TICKET")
    return table(heads, out, wrap=[len(heads) - 1])


def runs_table(runs) -> str:
    return table(["RUN", "ROLE", "MODEL", "STATUS", "OUTCOME", "COST", "TURNS", "STARTED"],
                 [(r["id"], r["role"], r["model"] or "-", r["status"], r["outcome"] or "-", usd(r["cost_usd"]),
                   r["num_turns"] if r["num_turns"] is not None else "-", when(r["started_at"])) for r in runs],
                 right=[0, 5, 6])


def times_section(t: ticket_times.Times) -> str:
    """One line per step (runs, merges and the waits between them), then how long koi worked and waited."""
    if not t.steps:
        return ""
    rows = [(s.label, when(s.start), duration(s.seconds), plain(s.outcome) or "-",
             "-" if s.cost is None else usd(s.cost)) for s in t.steps]
    return section("Time", table(["STEP", "START", "TOOK", "OUTCOME", "COST"], rows, right=[2, 4])
                   + f"\nworking {duration(t.working)}, waiting {duration(t.waiting)}")


def _body(text: str) -> str:
    """The ticket's markdown body without its empty sections."""
    out, buf = [], []
    for ln in text.strip().splitlines() + ["## "]:
        if ln.startswith("## "):
            while buf and not buf[-1].strip():
                buf.pop()
            if buf and any(x.strip() and x.strip() not in ("- [ ]",) for x in buf[1:]):
                out += buf + [""]
            buf = [ln]
        else:
            buf.append(ln)
    return "\n".join(out).strip()


PROOF_RUNS = 3
PROOF_LINES = 20
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")  # agent-written text must not drive the terminal


def proof_section(cfg, store, ticket) -> str:
    """The newest runs' proof files (text excerpts, image paths) and the no-proof reason."""
    dest = paths.proofs_dir(cfg.name) / ticket.id
    out = []
    for run in proof.index(dest)[:PROOF_RUNS]:
        out.append(f"run {run.get('run')} {run.get('role')} {when(run.get('at'))}"
                   + (f"  ({run['left_out']})" if run["left_out"] else ""))
        for f in run["files"]:
            name = str(f.get("stored"))
            if f.get("kind") == "image":
                out.append(f"  {dest / name}")
                continue
            out.append(f"  {f.get('name')}")
            try:
                out += ["    " + ln for ln in proof.excerpt(dest, name, PROOF_LINES).splitlines()]
            except OSError:
                out.append("    (file missing)")
    if reason := proof.shown_reason(ticket.meta, store.decisions(ticket.id, 200)):
        out.append(f"No proof: {reason}")
    if not out:
        return "Proof: none yet"
    return "PROOF\n" + _CONTROL.sub("", "\n".join(out))


def render(cfg, board, store, tid: str, decisions: int = 10, resolver: str | None = None) -> str:
    from koi.same_files import shares_with

    t = board.get(tid)
    m = t.meta
    cost = store.cost_for_ticket(t.id)
    runs = store.runs(t.id, 10)
    tokens = sum((r["input_tokens"] or 0) + (r["output_tokens"] or 0) for r in runs) if runs and "input_tokens" in runs[0].keys() else None
    held = needs.hold(t, cfg, store)
    head = kv([
        ("ID", t.id),
        ("Title", _wrap(t.title, width() - 14) or None),  # wrapped beside the longest key, never cut
        ("Status", sent_back.shown_status(t)
         + (f" ({plain(s)})" if (s := board.split_summary(t) or sent_back.note(t)) else "")),
        ("Needs you", f"{gates.wait_note(t)} (koi describe todo {t.id} {gates.open_gate(t)['id']})"
         if gates.open_gate(t) else f"{plain(held.text)} ({held.command})" if held else None),
        ("Priority", f"{t.priority} ({PRIORITY.get(t.priority, '')})"),
        ("Kind", t.kind),
        ("Size", _wrap(f"{m.get('complexity') or '-'}, {risk.line(m)}", width() - 14)),
        ("Role", t.role),
        ("Model", str(m.get("model") or "auto") + next(
            (f" (last run {r['model']}{_effort(r)}: {plain(r['model_reason'])})" for r in runs if r["model_reason"]), "")),
        ("Parent", m.get("parent") or None),
        ("Depends on", _list(t.depends_on)),
        ("Branch", m.get("branch") or "-"),
        ("PR", m.get("pr") or None),
        ("Cost", f"{usd(cost)} over {len(store.runs(t.id, 1000))} run(s)" + (f", {human(tokens)} tokens" if tokens else "")),
        ("Created", str(m.get("created") or "-")),
        ("Updated", str(m.get("updated") or "-")),
        ("Requested by", t.requested_by),
        ("Shares files", [f"{', '.join(f)} with {oid}" for oid, f in shares_with(cfg.repo, board.tickets(), t,
                                                                                    cfg.workflow).items()] or None),
        ("Resolver", plain(resolver) if resolver else None),
    ])
    parts = [head, _body(t.body)]
    decs = store.decisions(t.id, decisions)
    if decs:
        parts.append(section(f"Decisions (newest first; more: koi describe {t.id} -n 20)", decisions_table(decs)))
    else:
        parts.append(f"No decisions recorded for {t.id} yet.")
    if runs:
        parts.append(section("Runs", runs_table(runs)))
    parts.append(times_section(ticket_times.read(store, t.id)))
    hs = board.handoffs(t.id)
    if hs:
        parts.append(f"LATEST HANDOFF ({hs[-1].name})\n" + hs[-1].read_text().strip())
    text = times.localize("\n\n".join(p for p in parts if p))  # log and handoffs may carry tokens
    return f"{text}\n\n{proof_section(cfg, store, t)}"  # proof is shown as the agent wrote it


def release_info(cfg, store, board) -> dict:
    """Done tickets merged since the last release, the last tag and what holds the release up (read-only)."""
    try:
        ids = json.loads(store.get("unreleased_tickets") or "[]")
    except json.JSONDecodeError:
        ids = []
    unreleased = []
    for tid in ids if isinstance(ids, list) else []:
        try:
            t = board.get(str(tid))
        except (KeyError, BrokenTicketError):
            continue
        if t.status == "done":
            unreleased.append({"id": t.id, "title": t.title})
    try:
        last = gitops.last_tag(cfg.repo, f"refs/heads/{cfg.git.work_branch}") or gitops.last_tag(cfg.repo)
        last_date = gitops.tag_date(cfg.repo, last) if last else None
    except Exception:  # the repo is missing or unreadable
        last, last_date = None, None
    return {"unreleased": unreleased, "last_tag": last, "last_date": last_date, "mode": cfg.git.release,
            "blocked_since": store.get("release_blocked_since") or None, "failed": store.get("release_failed_msg")}


def release_waiting(cfg, store, board) -> str:
    """`koi get release`, first part: the done tickets no release has yet, and what holds the release up."""
    info = release_info(cfg, store, board)
    last = info["last_tag"] and f"{info['last_tag']} ({when(info['last_date'], date_only=True)})"
    return kv([("Waiting", [f"{t['id']}  {plain(t['title'])}" for t in info["unreleased"]] or "nothing"),
               ("Last release", last or "-"), ("Mode", info["mode"]),
               ("Held up since", info["blocked_since"] and when(info["blocked_since"])),
               ("Last failure", info["failed"] or None)])


def release_text(store, limit: int) -> str:
    """`koi get release`: each release decision (time, choice, reason) with its exact input below it."""
    from koi.ops_status import kind_decisions

    rows = kind_decisions(store, "release", limit)
    if not rows:
        return "No release decisions recorded yet."
    out = []
    for d in rows:
        out.append(f"{when(d.get('ts'))}  {d.get('choice', '')}  {plain(str(d.get('reason', '')))}")
        data = d.get("data") or {}
        if data.get("prompt"):
            out.append("  Input sent to the model:")
            out += ["    " + ln for ln in str(data["prompt"]).splitlines()]
        elif data:
            kids = data.get("open_children") or {}
            out.append(kv([("Tickets", list(data.get("tickets") or []) or "-"),
                           ("Unreleased lines", len(data.get("lines") or [])),
                           ("Open children", "; ".join(f"{k}: {', '.join(v)}" for k, v in kids.items()) or "-"),
                           ("Model", "not asked")], indent="  "))
    return "\n".join(out)
