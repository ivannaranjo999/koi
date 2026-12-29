"""The stored reason of a model choice (`runs.model_reason`) in plain words for the dashboard's ticket view. The stored
text stays as it is: koi reads it back (`escalation.py`, `fix_rounds.py`, `modelstats.py`)."""

from __future__ import annotations

import re

# (setting name or code in the stored text, what a person reads)
_WORDS = (
    (re.compile(r"quality_bias (\w+)"), r"set to prefer \1"),
    (re.compile(r"^default routing\b"), "usual choice"),
    (re.compile(r"\b(\w+)/(normal|sensitive)\b"), r"\1 ticket, \2 risk"),
    (re.compile(r"\blearn_turns\b"), "learning of turn limits"),
    (re.compile(r"\b([a-z]+)_([a-z]+)\b"), r"\1 \2"),  # any other code, such as a stage id
)


def plain(reason: str | None) -> str | None:
    for pattern, words in _WORDS:
        reason = pattern.sub(words, reason) if reason else reason
    return reason
