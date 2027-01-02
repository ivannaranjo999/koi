"""Why something waits (`koi describe T-3`, `koi get usage`): the one place for the whole
sentence, the numbers and the setting (docs/glance.md).

`ticket`: why a ticket waits. `around_usage`: what `koi get usage` says above and below its table."""
from __future__ import annotations

import re
import textwrap

from koi import dropped, glance, limit_reasons, machine_billing, queue, settings, settings_text, speed, times
from koi.textfmt import plain, symbols, table, when, width
from koi.views import ticket_card, usage as usage_view

USAGE_CODES = ("usage_slow", "usage_gate", "yours_first")
_CONTROL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f-\x9f]")  # agent-written text must not drive the terminal


def _wrap(text: str) -> str:
    lines = _CONTROL.sub(" ", times.localize(str(text))).strip().splitlines()
    return "\n".join(textwrap.fill(plain(ln), width(), break_long_words=False, break_on_hyphens=False) for ln in lines)


def _sentence(text: str) -> str:
    text = str(text).strip()
    return text[:1].upper() + text[1:] + ("" if text.endswith((".", "?", "!")) else ".") if text else ""


def window_table(windows) -> str:
    """The usage windows as bars with their pace and state; "" without a reading."""
    rows, unicode = [], symbols()
    for w in windows if isinstance(windows, list) else []:
        pct, ahead = w.get("pct"), w.get("ahead")
        rows.append((w.get("name"), glance.bar(pct, w.get("target"), unicode=unicode),
                     "?" if pct is None else f"{pct:.0f}%", "?" if ahead is None else f"{ahead:+.0f}" if ahead else "0",
                     state := glance.window_state(w),
                     usage_view.again(w, state), times.short(times.token(w.get("resets"))) or "-"))
    return table(["", "used", "", "pace", "now", "koi starts again", "resets"], rows, right=[2, 3]) + f"\n{glance.BAR_LEGEND}" if rows else ""


def setting_lines(project: str | None, keys: list[str]) -> str:
    """`setting  billing.pace (even)` per key and how to change it. Without a project only the settings of the whole
    computer have a value."""
    out = []
    for key in keys:
        value = ""
        try:
            if project or key in machine_billing.KEYS:
                value = f" ({settings_text.show(settings.resolve(project, key)['value'])})"
        except (ValueError, OSError):  # unknown to this version, or a project that cannot be read
            pass
        out.append(f"{'' if out else 'setting':<9}{key}{value}")
    if not out:
        return "setting  none changes this"
    return "\n".join([*out, f"change   koi set config {keys[0] if len(keys) == 1 else 'KEY'} VALUE"])


def _reasons(cfg, st, gate_info) -> list[str]:
    """The main reason in full, then the other ones in a line each."""
    main, gate = st.reasons[0], gate_info if isinstance(gate_info, dict) else {}
    parts = [window_table(gate.get("windows"))] if main.get("code") in USAGE_CODES else []
    text = main.get("text") or queue.info(str(main.get("code") or "")).title
    clears = ticket_card.when_clears(main)
    parts.append(_wrap(_sentence(text)) + (f"\n{_wrap(f'Ends {clears}.')}" if clears else ""))
    key = limit_reasons.setting_of(main, gate.get("setting"))
    parts.append(setting_lines(cfg.name, [key] if key else []))
    if also := [_wrap(f"also: {r.get('text') or r.get('code')}") for r in st.reasons[1:]]:
        parts.append("\n".join(also))
    return parts


def _needs(cfg, st) -> list[str]:
    parts = []
    for n in [n for n in st.needs if n.waits] or st.needs[:1]:
        parts.append(f"{_wrap(_sentence(n.raw.get('reason') or n.text))}\ndo       {n.command}")
    key = next((k for k in re.findall(r"koi set config (\S+)", parts[-1]) if k), "")
    return [*parts, setting_lines(cfg.name, [key] if key else [])]


_PLAIN = {"done": "It is done.", "split": "It was split: it is done when its parts are.",
          "paused": "A person paused it: koi does not start it until it is resumed.",
          "next": "Nothing holds it back: it starts as soon as an agent is free.",
          "new": "koi has not looked at it since it changed, or there is no saved queue: see again after its next tick.",
          "running": "It is being worked on now."}


def _stopped(more: str) -> str:
    """The one sentence that koi is stopped; `more`: what that means for the ticket asked about."""
    return _wrap(f"koi is stopped, so no agent starts ({glance.START_LINE}). {more}")


def ticket(cfg, board, store, tid: str, alive: bool, gate_info=None) -> str:
    """The first part of `koi describe T-3`: what it does or waits for, in full."""
    t, snap = board.get(tid), queue.load(store)
    st = ticket_card.state(cfg, store, board, t, snap, alive)
    parts = [f"{t.id}  {glance.symbol(st.symbol, symbols())} {st.word}"]
    if st.kind == "running" and not alive:
        parts.append(_stopped("This run goes on when koi starts again."))
    elif st.kind == "stopped":
        parts.append(_stopped(f"This is what koi saw last, {when(snap.get('ts'))}:" if st.reasons and snap else ""))
    if st.kind == "you":
        parts += _needs(cfg, st)
    elif st.kind in ("waits", "stopped") and st.reasons:
        parts += _reasons(cfg, st, gate_info)
    elif st.kind == "dropped":
        parts.append(_wrap(dropped.sentence(t)) + f"\ndo       {dropped.undrop_command(t.id)}")
    elif st.kind in _PLAIN and (alive or st.kind != "running"):
        parts.append(_wrap(_PLAIN[st.kind]) + (f"\ndo       koi resume {t.id}" if st.kind == "paused" else ""))
    return "\n\n".join(p for p in parts if p)


def around_usage(project: str | None, gate_info, facts) -> tuple[str, str]:
    """For `koi get usage`, about the whole koi (`gate_info`, `facts`: None while it is stopped): one line with the
    reason while it is paused or slowed down, else ""; and the settings that change the usage table or that reason."""
    info = speed.all_projects_info(gate_info, facts) if gate_info or facts else {}
    held = info.get("paused") or (info.get("max") is not None and info.get("allowed") is not None
                                  and info["allowed"] < info["max"])
    reason = glance.plain_words(info["button"], symbols()) if held else ""
    keys = list(dict.fromkeys(["billing.reserve_for_me", "billing.pace", *info.get("settings", [])]))
    return reason, setting_lines(project, keys)
