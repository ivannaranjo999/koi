"""Which language versions a project needs, which of them the agent image lacks, and the sentence about it. No AI.

The files are read by `toolchain_files`, the image is asked by `toolchain_image`."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from koi import toolchain_files as files
from koi import toolchain_image, toolchain_recipes, toolchain_spec as spec


@dataclass(frozen=True)
class Need:
    language: str
    wanted: str  # "2.7", "6", "3.8 or 3.9" or a constraint such as ">=5.3"
    kind: str  # files.PIN, CHOICE, RANGE or LEVEL
    source: str
    says: str = ""  # what a less trusted file says instead

    def label(self) -> str:
        where = f"{self.source}; {self.says}" if self.says else self.source
        return f"{spec.NAMES[self.language]} {self.wanted} ({where})"


def _safe(source: str) -> str:
    """A CI file name is text of the repository and ends up in kAI's prompt."""
    return re.sub(r"[^\w./-]", "?", source)[:80]


_READERS = {files.RANGE: spec.constraint, files.CHOICE: spec.choice}


def _value(claim: files.Claim):
    """A version, or the intervals of a constraint or a list; None when koi cannot read the text."""
    return _READERS.get(claim.kind, spec.pin)(claim.language, claim.text)


def _either(text: str) -> str:
    """`3.8, 3.9, 3.10` as `3.8, 3.9 or 3.10`."""
    return " or ".join(text.rsplit(", ", 1))


def _wanted(claim: files.Claim, value) -> str:
    if claim.kind == files.RANGE:
        return claim.text.strip()
    return _either(claim.text) if claim.kind == files.CHOICE else spec.show(value)


def _agrees(kept: list, other: files.Claim, value) -> bool:
    for claim, version in kept:
        if claim.kind in _READERS:  # `version` is intervals
            if claim.kind == other.kind == files.RANGE:
                return True
            if (spec.meet if other.kind in _READERS else spec.overlaps)(version, value):
                return True
        elif other.kind in _READERS:
            if spec.overlaps(value, version):
                return True
        elif other.kind == files.LEVEL and claim.kind == files.PIN:
            if spec.java_builds(version, value):
                return True
        elif version[:len(value)] == value[:len(version)]:
            return True
    return False


def _of_language(claims: list) -> list[Need]:
    """The most trusted files that say something decide. Versions they use count before constraints."""
    top = [(c, v) for c, v in claims if c.trust == claims[0][0].trust]
    ranges = [(c, v) for c, v in top if c.kind == files.RANGE]
    exact = [(c, v) for c, v in top if c.kind != files.RANGE]
    # "3" says nothing next to "3.9", nor next to a list or constraint that allows some 3
    pins = [v for c, v in exact if c.kind != files.CHOICE]
    allowed = [v for c, v in top if c.kind in _READERS]
    exact = [(c, v) for c, v in exact if c.kind == files.CHOICE or not (
        spec.bare(c.language, v)
        and (spec.refined(v, pins) or any(spec.overlaps(a, v) for a in allowed)))]
    kept = exact or ranges
    says = next((f"{_safe(c.source)} says {_wanted(c, v)}"
                 for c, v in claims if not _agrees(kept, c, v)), "")
    out: dict[str, Need] = {}
    for claim, value in kept:
        wanted = _wanted(claim, value)
        out.setdefault(wanted, Need(claim.language, wanted, claim.kind, _safe(claim.source), says))
    return sorted(out.values(), key=lambda n: [int(d) for d in re.findall(r"\d+", n.wanted)])


def needs(repo: Path) -> list[Need]:
    """The language versions the project needs, by language. Reads files only."""
    by_language: dict[str, list] = {}
    for claim in files.claims(Path(repo)):
        value = _value(claim)
        if value:
            by_language.setdefault(claim.language, []).append((claim, value))
    return [n for lang in spec.NAMES if lang in by_language for n in _of_language(by_language[lang])]


def has(versions: list, need: Need) -> bool:
    """Whether one of the installed `versions` meets the need."""
    if need.kind in _READERS:
        allowed = _READERS[need.kind](need.language, need.wanted)
        return any(spec.allows(allowed, v) for v in versions)
    wanted = spec.pin(need.language, need.wanted)
    if need.kind == files.LEVEL:
        return any(spec.java_builds(v, wanted) for v in versions)
    return any(v[:len(wanted)] == wanted for v in versions)


def missing(found: list[Need], image: str, run=None) -> list[Need] | None:
    """The needs `image` does not meet; None when the image cannot be asked."""
    have = toolchain_image.installed(image, run) if found else {}
    return None if have is None else [n for n in found if not has(have.get(n.language, []), n)]


def recipes_for(lacking: list[Need]) -> tuple[list[toolchain_recipes.Recipe], list[Need]]:
    """The recipes that add what is lacking, and the needs koi has no recipe for. Exact versions choose first; of the
    versions a looser need allows, one that is added anyway is enough, else the oldest."""
    chosen: list[toolchain_recipes.Recipe] = []
    without = []
    for need in sorted(lacking, key=lambda n: n.kind != files.PIN):
        fits = sorted((r for r in toolchain_recipes.RECIPES
                       if r.language == need.language and has([r.release_numbers], need)),
                      key=lambda r: (r not in chosen, r.release_numbers))
        if not fits:
            without.append(need)
        elif fits[0] not in chosen:
            chosen.append(fits[0])
    return chosen, without


def no_recipe(without: list[Need]) -> str:
    """What a person does about versions koi cannot add."""
    return (f"koi has no recipe for {', '.join(n.label() for n in without)}: set `runner.image` to an image of your own "
            "that has what the project needs")


BUILD_COMMAND = "koi run image --for-project"


def _hint(lacking: list[Need]) -> str:
    chosen, without = recipes_for(lacking)
    build = f"run `{BUILD_COMMAND}`: koi shows the image it would build for this project and asks first"
    return "; ".join([*([build] if chosen else []), *([no_recipe(without)] if without else [])])


def _listed(found: list[Need]) -> str:
    labels = [n.label() for n in found]
    return "needs " + " and ".join(filter(None, [", ".join(labels[:-1]), labels[-1]]))


@dataclass(frozen=True)
class Report:
    sentence: str
    hint: str = ""
    ok: bool = False  # nothing for the person to do
    lacking: tuple[str, ...] = ()  # the needs the image does not meet


def report(repo: Path, runner: str, image: str) -> Report | None:
    """What to tell a person about the project's language versions; None when there is nothing to tell."""
    try:
        found = needs(repo)
    except Exception:  # noqa: BLE001 - never stops setup or `koi doctor`
        return None
    if not found:
        return None
    if runner != "docker":
        return Report(f"{_listed(found)}; not checked: agents run on this machine, not in the agent image", ok=True)
    lacking = missing(found, image)
    if lacking is None:
        return Report(f"{_listed(found)}; not checked: Docker or the agent image is not available",
                      "run `koi run image`, then `koi doctor`")
    if not lacking:
        return None
    lacks = {1: "does not have it", 2: "has neither"}.get(len(lacking), "has none of them")
    return Report(f"{_listed(lacking)}; the agent image {lacks}",
                  _hint(lacking), lacking=tuple(n.label() for n in lacking))
