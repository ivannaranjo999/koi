"""The risk of a ticket: what an agent's rating becomes on the board and the text that shows it (pure).

What sensitive means is written once, for the agents, in `roles/_common.md`."""

from __future__ import annotations

from koi.quality_bias import SENSITIVE

RISKS = ("normal", SENSITIVE)
NO_REASON = "rated sensitive without a reason (risk_reason): counts as normal"
MAX_REASON = 300


def rated(given: dict) -> tuple[dict[str, str], str]:
    """(front matter fields, log note) for the `risk` and `risk_reason` an agent wrote (result.json or a split
    ticket's front matter). No fields when it gave no known risk; sensitive needs a reason, else it is normal."""
    risk = given.get("risk")
    if risk not in RISKS:
        return {}, ""
    raw = given.get("risk_reason")
    reason = " ".join(raw.split())[:MAX_REASON] if isinstance(raw, str) else ""
    if risk != SENSITIVE:
        return {"risk": risk}, ""
    if not reason:
        return {"risk": "normal"}, NO_REASON
    return {"risk": risk, "risk_reason": reason}, ""


def reason(meta: dict) -> str:
    """The stored reason of a sensitive ticket; "" for a normal one or an older rating without a reason."""
    return str(meta.get("risk_reason") or "") if meta.get("risk") == SENSITIVE else ""


def line(meta: dict) -> str:
    """`risk normal`, `risk sensitive` or `risk sensitive: <reason>`."""
    why = reason(meta)
    return f"risk {meta.get('risk') or 'normal'}" + (f": {why}" if why else "")
