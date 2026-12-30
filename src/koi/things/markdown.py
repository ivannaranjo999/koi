"""The verb table as markdown: the table of docs/cli.md (`python3 -m koi.things --markdown`) and the two lists of kAI's brief."""
from __future__ import annotations

from koi.kai import inside
from koi.things import table


def _words(thing: table.Thing) -> str:
    """Every word of a thing, the one `koi get` shows first."""
    first = thing.word(table.LIST_VERB)
    return ", ".join(f"`{w}`" for w in dict.fromkeys((first, *thing.words)))


def docs_table() -> str:
    """One row per thing, one column per verb."""
    verbs = table.verbs()
    rows = [["Thing", *(f"`{v}`" for v in verbs), "What it is"], ["---", *(":-:" for _ in verbs), "---"]]
    rows += [[_words(t), *("yes" if v in t.verbs else "" for v in verbs), t.help] for t in table.things()]
    return "".join("| " + " | ".join(row) + " |\n" for row in rows)


def kai_things() -> str:
    """The things and the verbs that work inside kAI's container."""
    rows = []
    for t in table.things():
        if works := [v for v, entry in t.verbs.items() if entry.in_kai]:
            rows.append(f"- {_words(t)}: {t.help}. {', '.join(works)}")
    return "\n".join(rows)


def host_only() -> str:
    """What only the human can run, on their computer: the commands beside the verbs, then one line per verb."""
    rows = ["- " + ", ".join(f"`koi {c}`" for c in sorted(inside.HOST))]
    for verb in table.verbs():
        if names := [t.word(verb) for t in table.with_verb(verb) if not t.verbs[verb].in_kai]:
            rows.append(f"- `koi {verb}`: " + ", ".join(f"`{n}`" for n in names))
    return "\n".join(rows)
