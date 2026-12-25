"""Why koi runs fewer agents than it may: the gate and speed sentences (T-298, T-299). Pure, no `ops` import.

`speed_info` gives the short headline (`text`, worded in `koi.reason`, T-377) and the long sentence with the numbers and
the setting (`detail`).

Sentences are built with UTC time tokens (`times.token`). `raw=True` keeps them, for text that is stored or sent to
the dashboard; the default turns them into this process's local time, for the CLI and Telegram (T-440).
"""

from __future__ import annotations

from koi import glance, limit_reasons
from koi import pause as pause_mod
from koi import reason
from koi import times


def gate_text(gate_info, running: int | None = None, with_resume: bool = True, with_setting: bool = True,
              raw: bool = False) -> str:
    """One muted sentence on why koi runs fewer agents than max_parallel; "" at full capacity or without info.

    The gate only limits new starts, so the wording depends on how many agents R run now vs. allowed A (max M):
    R <= A: `Slowed to A of M agents: ...`; R > A >= 1: `Slowing down: ...`; A == 0, R > 0: `Pausing: ...`;
    A == 0, R == 0: `Paused: ...`. Unknown R (old state.json) keeps the old message.
    Shared by `koi status`, the dashboard, Telegram and the pacing decision record.
    """
    if not isinstance(gate_info, dict) or not gate_info.get("message"):
        return ""
    allowed, mx = gate_info.get("allowed"), gate_info.get("max")
    if gate_info.get("kind") in ("", "full", None) or (isinstance(allowed, int) and isinstance(mx, int) and allowed >= mx):
        return ""
    if running is None:
        running = gate_info.get("running")
    if not isinstance(running, int) or isinstance(running, bool):
        running = None
    numbers = str(gate_info.get("numbers") or "")
    when = times.token(gate_info.get("resume_at"))
    text = str(gate_info["message"]).rstrip(".")
    resume_added = False
    if isinstance(allowed, int) and isinstance(mx, int) and running is not None:
        if allowed == 0 and running > 0:
            # "until <time>" is part of the Pausing sentence, so it stays even with with_resume=False
            text = (f"Pausing: the {running} running agent{'s' if running != 1 else ''} "
                    f"{'finishes' if running == 1 else 'finish'}, then koi waits" + (f" until {when}" if when else ""))
            resume_added = True
        elif allowed >= 1 and running > allowed and numbers:
            n = running - allowed
            text = (f"Slowing down: {running} agent{'s' if running != 1 else ''} running, no new agent starts until "
                    f"{n} finish{'es' if n == 1 else ''} (limit now {allowed} of {mx}: {numbers})")
        elif allowed >= 1 and numbers:
            text = f"Slowed to {allowed} of {mx} agents: {numbers}"
    if with_resume and when and not resume_added:
        text += f"; back to full about {when}"
    if with_setting and gate_info.get("setting"):
        text += f" (your setting: {gate_info['setting']})"
    return text if raw else times.localize(text)


def gate_line(gate_info, running: int | None = None, with_resume: bool = True, with_setting: bool = True,
              raw: bool = False) -> str:
    """Alias of `gate_text` kept for the dashboard and `koi status` callers."""
    return gate_text(gate_info, running, with_resume, with_setting, raw)


def gate_info_of(gate, max_parallel: int, running: int) -> dict:
    """Structured gate (same keys as the supervisor's `gate_info`) for callers without a supervisor (Telegram, engine).

    `max` is this project's `max_parallel`; the supervisor's own `_gate_info` uses the global cap instead.
    `running` should be `Engine.running_for_gate()` (all projects when the subscription budget is shared).
    """
    return {"kind": gate.kind or ("full" if gate.allowed >= max_parallel else ""), "allowed": min(gate.allowed, max_parallel),
            "max": max_parallel, "message": gate.message or gate.reason, "reason": gate.reason, "numbers": gate.numbers,
            "resume_at": gate.resume_at.isoformat() if gate.resume_at else None,
            "setting": getattr(gate, "setting", None), "running": running,
            "cause": getattr(gate, "cause", "") or _cause_of_kind(gate.kind),
            "windows": list(getattr(gate, "windows", []) or []), "also": getattr(gate, "also", ""),
            "window": getattr(gate, "window", ""), "line": getattr(gate, "line", None)}


def _cause_of_kind(kind) -> str:
    from koi.budget import CAUSE_OF_KIND  # lazy: budget imports config only, keep ops light
    return CAUSE_OF_KIND.get(kind or "", "")


CAUSE_LABEL = {"week_pace": "Week pacing", "session_pace": "Session pacing", "usage_line": "Usage line",
               "unknown_usage": "Usage unknown", "api_cap": "API budget", "paused": "Paused by you",
               "same_file_cap": "Same-file cap", "no_work": "No ready work", "full": "Full speed",
               "held": "Held back", "usage_pause": pause_mod.LABEL["usage_pause"]}
_WAY_BACK = {"week_pace": "full speed again when the week catches up",
             "session_pace": "full speed again when the session catches up",
             "usage_line": "full speed again after the usage reset",
             "unknown_usage": "full speed again once koi can read your Claude usage",
             "api_cap": "full speed again when the spending cap resets"}


def _int(v) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def speed_info(gate_info, running: int | None = None, mx: int | None = None, paused: bool = False,
               same_file: int = 0, uncapped: int | None = None, *, pause: dict | None = None,
               ready: int | None = None, held: list | None = None, windows: list | None = None, raw: bool = False) -> dict:
    """Why koi runs fewer agents than it may, as data (T-299): `cause`, `label`, `text` (the short headline, never empty),
    `detail` (the long sentence with numbers, way back and setting), `short` (top-bar pill), `word` (`glance.cause_word`),
    the agent numbers, the windows and the settings that change it.

    T-365: `pause` (`pause.pause_state`) names a pause (by you, week/session pacing, usage limit...) and wins over
    the gate; `ready` > 0 never ends as "No ready work" (that is `held`: ready tickets wait for something else).
    T-410: `held` (`limit_reasons.held`) names the limit that keeps tickets waiting while agents are free, also when a
    gate slows koi but its allowed agents are not all used.
    `windows`: the usage windows to show while no gate was asked.
    Causes: paused (by you) > a usage pause > the gate's (week_pace | session_pace | usage_line | unknown_usage | api_cap) >
    the main limit in `held` (its queue code) > same_file_cap > held > no_work > full. Old state.json without `cause`/`windows` falls back to the gate's kind.
    """
    gi = gate_info if isinstance(gate_info, dict) else {}
    running = _int(running) if running is not None else _int(gi.get("running"))
    mx = _int(mx) or _int(gi.get("max"))
    allowed = _int(gi.get("allowed"))
    gmax = _int(gi.get("max"))
    smax, sallowed, uncapped = _int(gi.get("scope_max")), _int(gi.get("scope_allowed")), _int(uncapped)
    # the gate limits only its own scope (one project or one shared budget); the rest of koi keeps its slots
    if smax is not None and sallowed is not None and uncapped is not None and mx is not None:
        if uncapped > smax:  # unclamped sizes: max_agents_total caps the sum, not the scope's share
            allowed = min(mx, sallowed + (uncapped - smax))
    elif allowed is not None and gmax is not None and mx is not None and mx > gmax:  # old state.json / callers
        allowed = max(0, mx - (gmax - allowed))
    limited = bool(gi.get("message")) and gi.get("kind") not in ("", "full", None) and allowed is not None \
        and mx is not None and allowed < mx
    main = limit_reasons.summary(held) if running is not None and mx is not None and running < mx else None
    if main and limited and running < allowed:  # the gate still has room: it is not what holds the tickets
        limited = False
    if main and main["code"] == "same_files":  # has its own sentence below
        same_file, main = main["count"], None
    elif main:
        same_file = 0
    cause = "full"
    if pause is None and paused:
        pause = {"by": "you", "cause": "paused", "until": None, "numbers": ""}
    if pause:
        cause = "paused" if pause.get("by") == "you" else pause.get("by") or "usage_pause"
    elif limited:
        cause = gi.get("cause") or _cause_of_kind(gi.get("kind")) or "usage_line"
    elif running is not None and mx is not None and running < mx:
        cause = main["code"] if main else "same_file_cap" if same_file else "held" if _int(ready) else "no_work"
    agents = (f"{running} of {mx} agents" if running is not None and mx is not None
              else f"up to {mx} agents" if mx is not None else "")
    main = main if main and cause == main["code"] else None
    label = main["label"] if main else CAUSE_LABEL.get(cause, cause.replace("_", " ").capitalize())
    when = times.token(gi.get("resume_at")) if limited else ""
    if pause:
        text = pause_mod.pause_text(pause, raw=True)
    elif main:
        text = reason.limit(main, running, mx)
    else:
        text = reason.short(cause, window=str(gi.get("window") or ""), line=gi.get("line"), until=when, running=running,
                            mx=mx, stop=limited and allowed == 0, same_file=int(same_file or 0), ready=_int(ready) or 0)
    if pause:
        detail = f"{pause_mod.pause_detail(pause, raw=True)}. {agents or 'no new agents'}"
        when, limited = "", False
    elif main:
        n = main["count"]
        detail = main["text"] + (f"; {n} ticket{'s' if n != 1 else ''} wait{'s' if n == 1 else ''}" if n else "")
        detail += (f"; also {', '.join(x.lower() for x in main['also'])}" if main["also"] else "") + f". {agents}"
    elif cause == "full":
        detail = f"Full speed: {agents}" if agents else "Full speed"
    elif cause == "same_file_cap":
        n = int(same_file)
        detail = (f"Same-file cap: {n} ticket{'s' if n != 1 else ''} wait{'s' if n == 1 else ''} because in-flight "
                f"tickets touch the same files (limits.max_same_file). {agents}; full speed again when those merge")
    elif cause == "held":
        n = int(ready)
        detail = f"Held back: {n} ready ticket{'s' if n != 1 else ''} wait{'s' if n == 1 else ''}; see koi ls for why. {agents}"
    elif cause == "no_work":
        detail = f"No ready work: {agents}; the rest waits for dependencies, reviews or you"
    else:
        numbers = str(gi.get("numbers") or gi.get("message") or "").rstrip(".")
        if gi.get("also"):
            numbers += f"; also {gi['also']}"
        eff = agents
        if allowed is not None and running is not None and mx is not None:  # the effect, worded as in T-298
            if allowed == 0 and running > 0:
                eff = (f"Pausing: the {running} running agent{'s' if running != 1 else ''} "
                       f"{'finishes' if running == 1 else 'finish'}, then koi waits")
            elif allowed == 0:
                eff = f"Paused: 0 of {mx} agents"
            elif running > allowed:
                n = running - allowed
                eff = (f"Slowing down: {running} of {mx} agents running, no new agent starts until "
                       f"{n} finish{'es' if n == 1 else ''} (limit {allowed})")
            else:
                eff = f"{agents} (limit {allowed})"
        way = f"full speed again around {when}" if when else _WAY_BACK.get(cause, "full speed again later")
        detail = f"{label}: {numbers}. {eff}; {way}" if numbers else f"{label}. {eff}; {way}"
        if gi.get("setting"):
            detail += f" (setting: {gi['setting']})"
    short = label + (f" · {running}/{mx}" if running is not None and mx is not None else "")
    settings = []
    if cause in ("week_pace", "session_pace", "usage_line", "unknown_usage", "api_cap", "full", "no_work", "usage_pause", "held"):
        for k in ([gi.get("setting")] if gi.get("setting") else []) + (
                ["billing.pace", "billing.pace_week_slow", "billing.pace_resume_margin", "billing.reserve_for_me"] if cause != "api_cap" else []) \
                + ["billing.max_parallel"]:
            if k and k not in settings:
                settings.append(k)
    elif cause == "same_file_cap":
        settings = ["limits.max_same_file", "billing.max_parallel"]
    elif main:
        settings = list(dict.fromkeys(main["settings"] + ["billing.max_parallel"]))
    also = gi.get("also") or ""
    if not raw:
        text, detail, also = times.localize(text), times.localize(detail), times.localize(also)
    return {"cause": cause, "label": label, "text": text, "detail": detail, "short": short,
            "word": glance.cause_word(cause),
            "why": "by you" if cause == "paused" else glance.cause_word(cause), "running": running, "max": mx,
            "allowed": 0 if pause else allowed if limited else mx, "paused": bool(pause), "windows": list(gi.get("windows") or windows or []),
            "also": also, "resume_at": (pause.get("until") if pause else gi.get("resume_at") if limited else None), "settings": settings}


def speed_sentence(gate_info, running: int | None = None, mx: int | None = None, paused: bool = False,
                   same_file: int = 0, uncapped: int | None = None, *, pause: dict | None = None,
                   ready: int | None = None, held: list | None = None) -> str:
    """The short headline: what stops or slows koi and when it ends; `Full speed: 2 of 2 agents.` when unrestricted."""
    return speed_info(gate_info, running, mx, paused, same_file, uncapped, pause=pause, ready=ready,
                      held=held)["text"]


def all_projects_info(gate_info, speed) -> dict:
    """`speed_info` of the whole koi from the supervisor's facts (`gate_info` and `speed` of state.json)."""
    sp = speed if isinstance(speed, dict) else {}
    gi = gate_info if isinstance(gate_info, dict) else {}
    running = _int(sp.get("running"))
    return speed_info(gate_info, running=running if running is not None else _int(gi.get("running")),
                      mx=_int(sp.get("max")) or _int(gi.get("max")), paused=bool(sp.get("paused")),
                      same_file=_int(sp.get("same_file")) or 0, uncapped=sp.get("uncapped"),
                      pause=sp.get("pause") if isinstance(sp.get("pause"), dict) else None, ready=_int(sp.get("ready")),
                      held=sp.get("held"), windows=sp.get("windows"))


def all_projects_speed(gate_info, speed) -> str:
    """The whole-koi speed sentence for `koi status` with several projects (T-299), from the supervisor's facts."""
    return all_projects_info(gate_info, speed)["text"]
