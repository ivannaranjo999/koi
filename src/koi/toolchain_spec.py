"""Language versions and version constraints: how they are written, shown and compared. Pure."""
from __future__ import annotations

import re

NAMES = {"java": "Java", "python": "Python", "php": "PHP", "node": "Node", "ruby": "Ruby", "go": "Go"}
_MAJOR_ONLY = ("java", "node")  # a release of these is named by its first number
_VERSION = re.compile(r"v?(\d{1,4}(?:\.\d{1,6}){0,3})(?:\.[x*])?")
_TERM = re.compile(r"(>=|<=|==|!=|~=|~>|\^|~|>|<|=)? {0,3}v?(\d{1,4}(?:\.(?:\d{1,6}|\*|x)){0,3})")
_CONSTRAINT = re.compile(r"[\w.*^~<>=!|, -]{1,60}")
_JDK = re.compile(r"(?:openjdk|oraclejdk|temurin|jdk|corretto)-?(1\.\d|\d{1,2})(?!\d)")
_TOP = (10 ** 9,)

Version = tuple[int, ...]
Interval = tuple[Version, Version]  # lowest allowed, first one no longer allowed


def pin(language: str, text: str) -> Version | None:
    """One version such as `2.7.18`, `v18` or Java's `1.6`, cut to what names a release; None if it is not one."""
    m = _VERSION.fullmatch(text.strip())
    if not m:
        return None
    parts = [int(p) for p in m[1].split(".")]
    parts = release(language, parts)
    return tuple(parts[:1 if language in _MAJOR_ONLY else 2])


def release(language: str, parts: list[int]) -> list[int]:
    """The numbers of a version as its release is counted: Java's `1.8.0` is Java 8."""
    return parts[1:] if language == "java" and parts[0] == 1 and len(parts) > 1 else parts


def jdk(text: str) -> str | None:
    """The Java version in a name such as `temurin-17.0.2+8`, `openjdk8` or `3-jdk-8`."""
    m = _JDK.search(text)
    return m[1] if m else None


def bare(language: str, version: Version) -> bool:
    """A first number alone that does not name a release, such as Python `3`."""
    return len(version) == 1 and language not in _MAJOR_ONLY


def refined(version: Version, others: list[Version]) -> bool:
    """Whether one of `others` names a release of `version`, as 3.9 does for 3."""
    return any(len(o) > len(version) and o[:len(version)] == version for o in others)


def show(version: Version) -> str:
    return ".".join(map(str, version))


def _bump(version: Version) -> Version:
    return (*version[:-1], version[-1] + 1)


def _term(language: str, op: str, v: Version) -> Interval:
    if op == ">=":
        return v, _TOP
    if op == ">":
        return (*v, 1), _TOP
    if op == "<=":
        return (), _bump(v)
    if op == "<":
        return (), v
    if op == "!=":
        return (), _TOP
    if op == "^":
        return v, _bump(v[:1] if v[0] or len(v) == 1 else v[:2])
    if op in ("~", "~>", "~="):  # npm's `~1.2` stays below 1.3, the others below 2
        keep = v[:2] if op == "~" and language == "node" else v[:-1]
        return v, _bump(keep or v)
    return v, _bump(v)


def constraint(language: str, text: str) -> list[Interval] | None:
    """A constraint such as `>=5.3`, `^7.2 || ^8.0` or `18.x` as alternative intervals; None if koi cannot read it."""
    if not _CONSTRAINT.fullmatch(text.strip()):
        return None
    out = []
    for alternative in re.split(r"\|\|?", text):
        alternative = re.sub(r"^ {0,3}(v?[\d.x*]{1,30}) {1,3}- {1,3}(?=v?\d)", r">=\1,<=", alternative)  # `1.0 - 2.0`
        low: Version = ()
        high: Version = _TOP
        terms = _TERM.findall(alternative)
        if not terms:
            return None
        for op, number in terms:
            parts = tuple(int(p) for p in number.split(".") if p not in ("*", "x"))
            a, b = _term(language, op, parts)
            low, high = max(low, a), min(high, b)
        out.append((low, high))
    return out


def choice(language: str, text: str) -> list[Interval]:
    """A list of versions such as `3.8, 3.9 or 3.10`, of which any one will do."""
    found = (pin(language, v) for v in re.findall(r"[\d.]*\d", text))
    return [(v, _bump(v)) for v in found if v]


def meet(first: list[Interval], second: list[Interval]) -> bool:
    """Whether some release is allowed by both."""
    return any(max(a, c) < min(b, d) for a, b in first for c, d in second)


def overlaps(intervals: list[Interval], version: Version) -> bool:
    """Whether any release of `version` (2.7 means every 2.7.x) is allowed."""
    return meet(intervals, [(version, _bump(version))])


def allows(intervals: list[Interval], installed: Version) -> bool:
    return any(low <= installed < high for low, high in intervals)


def java_builds(jdk: Version, level: Version) -> bool:
    """Whether a JDK can compile for a source level: newer ones dropped the old levels."""
    oldest = 8 if jdk[0] >= 20 else 7 if jdk[0] >= 12 else 6 if jdk[0] >= 9 else 1
    return oldest <= level[0] <= jdk[0]
