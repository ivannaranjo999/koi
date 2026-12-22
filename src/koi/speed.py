"""Why koi runs fewer agents than it may, as data (T-299, T-377). Pure; `ops` re-exports every name.

`text` is the one short headline from `koi.reason`; `detail` keeps the long sentence with the numbers and the setting.
"""
from __future__ import annotations

from koi import pause as pause_mod, reason


def _when(iso) -> str:
    return pause_mod.when_text(iso) if iso else ""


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
               ready: int | None = None) -> dict:
    """Why koi runs fewer agents than it may, as data (T-299): `cause`, `label`, `text` (the short headline, never empty), `detail` (the long sentence),
    `short` (top-bar pill), the agent numbers, the windows and the settings that change it.

    T-365: `pause` (`pause.pause_state`) names a pause (by you, week/session pacing, usage limit...) and wins over
    the gate; `ready` > 0 never ends as "No ready work" (that is `held`: ready tickets wait for something else).
    Causes: paused (by you) > a usage pause > the gate's (week_pace | session_pace | usage_line | unknown_usage | api_cap) >
    same_file_cap > no_work > full. Old state.json without `cause`/`windows` falls back to the gate's kind.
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
    cause = "full"
    if pause is None and paused:
        pause = {"by": "you", "cause": "paused", "until": None, "numbers": ""}
    if pause:
        cause = "paused" if pause.get("by") == "you" else pause.get("by") or "usage_pause"
    elif limited:
        cause = gi.get("cause") or _cause_of_kind(gi.get("kind")) or "usage_line"
    elif running is not None and mx is not None and running < mx:
        cause = "same_file_cap" if same_file else "held" if _int(ready) else "no_work"
    agents = (f"{running} of {mx} agents" if running is not None and mx is not None
              else f"up to {mx} agents" if mx is not None else "")
    label = CAUSE_LABEL.get(cause, cause.replace("_", " ").capitalize())
    when = _when(gi.get("resume_at")) if limited and gi.get("resume_at") else ""
    if pause:
        nums = f" ({pause['numbers']})" if pause.get("numbers") else ""
        text = f"{pause_mod.pause_text(pause)}{nums} {agents or 'no new agents'}."
        when, limited = "", False
    elif cause == "full":
        text = f"Full speed: {agents}" if agents else "Full speed"
    elif cause == "same_file_cap":
        n = int(same_file)
        text = (f"Same-file cap: {n} ticket{'s' if n != 1 else ''} wait{'s' if n == 1 else ''} because in-flight "
                f"tickets touch the same files (limits.max_same_file). {agents}; full speed again when those merge")
    elif cause == "held":
        n = int(ready)
        text = f"Held back: {n} ready ticket{'s' if n != 1 else ''} wait{'s' if n == 1 else ''}; see koi ls for why. {agents}"
    elif cause == "no_work":
        text = f"No ready work: {agents}; the rest waits for dependencies, reviews or you"
    else:
        detail = str(gi.get("numbers") or gi.get("message") or "").rstrip(".")
        if gi.get("also"):
            detail += f"; also {gi['also']}"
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
        text = f"{label}: {detail}. {eff}; {way}" if detail else f"{label}. {eff}; {way}"
        if gi.get("setting"):
            text += f" (setting: {gi['setting']})"
    detail = text
    if pause:
        text = pause_mod.pause_text(pause)
    else:
        stop = limited and allowed == 0
        text = reason.short(cause, window=str(gi.get("window") or ""), line=gi.get("line"),
                            until=_when(gi.get("resume_at")) if limited else "", running=running, mx=mx,
                            stop=stop, same_file=int(same_file or 0), ready=_int(ready) or 0)
    short = label + (f" · {running}/{mx}" if running is not None and mx is not None else "")
    settings = []
    if cause in ("week_pace", "session_pace", "usage_line", "unknown_usage", "api_cap", "full", "no_work", "usage_pause", "held"):
        for k in ([gi.get("setting")] if gi.get("setting") else []) + (
                ["billing.pace", "billing.pace_week_slow", "billing.reserve_for_me"] if cause != "api_cap" else []) \
                + ["billing.max_parallel"]:
            if k and k not in settings:
                settings.append(k)
    elif cause == "same_file_cap":
        settings = ["limits.max_same_file", "billing.max_parallel"]
    return {"cause": cause, "label": label, "text": text, "detail": detail, "short": short, "running": running, "max": mx,
            "allowed": 0 if pause else allowed if limited else mx, "paused": bool(pause), "windows": list(gi.get("windows") or []),
            "also": gi.get("also") or "", "resume_at": (pause.get("until") if pause else gi.get("resume_at") if limited else None), "settings": settings}


def speed_sentence(gate_info, running: int | None = None, mx: int | None = None, paused: bool = False,
                   same_file: int = 0, uncapped: int | None = None, *, pause: dict | None = None,
                   ready: int | None = None) -> str:
    """One plain sentence: root cause, numbers, effect, way back; `Full speed: 2 of 2 agents` when unrestricted."""
    return speed_info(gate_info, running, mx, paused, same_file, uncapped, pause=pause, ready=ready)["text"]


def all_projects_speed(gate_info, speed) -> str:
    """The whole-koi speed sentence for `koi status` with several projects (T-299), from the supervisor's facts."""
    sp = speed if isinstance(speed, dict) else {}
    gi = gate_info if isinstance(gate_info, dict) else {}
    running = _int(sp.get("running"))
    return speed_sentence(gate_info, running=running if running is not None else _int(gi.get("running")),
                          mx=_int(sp.get("max")) or _int(gi.get("max")), paused=bool(sp.get("paused")),
                          same_file=_int(sp.get("same_file")) or 0, uncapped=sp.get("uncapped"),
                          pause=sp.get("pause") if isinstance(sp.get("pause"), dict) else None, ready=_int(sp.get("ready")))
