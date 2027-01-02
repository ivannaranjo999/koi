"""`koi get config`: the settings that differ from their default; every one with `--all` (docs/glance.md)."""
from __future__ import annotations

import textwrap
from typing import NamedTuple

from koi import config as config_mod, config_template
from koi import machine_billing, places, settings, settings_registry, settings_sections, settings_text, textfmt
from koi.kai import inside

WIDE = 100  # from this width the short view also says where a value is set and what it is
WHAT_WORDS = 8
# written into project files by the longer template of earlier versions
_EARLIER_INIT_KEYS = frozenset("""billing.max_parallel billing.reserve_for_me billing.pace billing.per_ticket_usd
billing.per_day_usd billing.per_month_usd runner.image runner.tool_versions runner.package_cache_gb runner.cpus
runner.memory limits.run_timeout_min limits.verify_cpus git.remote git.release git.push models.small models.medium
models.large brain.enabled""".split())


class Row(NamedTuple):
    place: str
    key: str
    value: str
    default: str
    applies: str
    origin: str
    what: str
    changed: bool  # part of the short view
    entry: dict  # the setting for -o json, the same in every line of it


def _init_keys() -> set[str]:
    """Keys `koi init` writes, or wrote, into a project file: there, a value equal to its default is nobody's choice."""
    import yaml

    class Blank(dict):
        def __missing__(self, name):
            return "x"

    def walk(node, prefix=""):
        for k, v in node.items():
            yield prefix + str(k)
            if isinstance(v, dict):
                yield from walk(v, f"{prefix}{k}.")

    return set(walk(yaml.safe_load(config_template.TEMPLATE.format_map(Blank())))) | _EARLIER_INIT_KEYS


def entry(s, info: dict) -> dict:
    """One setting as plain data; `info` as `settings.resolve` gives it. A secret only says whether it is set."""
    return {"key": s.key, "value": inside.secret_state(info["set"]) if s.secret else info["value"],
            "default": None if s.secret else info["default"], "origin": info["origin"], "secret": s.secret,
            "place": places.place_of(s.key, s.group), "group": s.group, "applies": "restart" if s.restart else "live",
            "help": s.help}


def rows(project: str | None, group: str | None) -> tuple[list[Row], bool, object]:
    """(rows in registry order, whether project settings were left out, the project's config or None)."""
    cfg = None
    if project is not None:
        try:
            cfg = config_mod.load(project, with_secrets=False)
        except Exception:  # noqa: BLE001 - a broken file must not stop the listing
            pass
    out, skipped, written = [], False, _init_keys()
    for s in settings_registry.all_settings(group):
        if project is None and s.scope not in ("global", "secret_shared") and s.key not in machine_billing.KEYS:
            skipped = True
            continue
        info = settings.resolve(project, s.key)
        origin, missing = info["origin"], False
        if s.secret:
            value, default = inside.secret_state(info["set"]), "-"
            changed = bool(info["set"])
        else:
            value = settings_text.show(info["value"])
            default = "(required)" if s.key == "project.repo" else settings_text.show(info["default"])
            missing = s.key == "project.repo" and not info["value"]
            from_init = origin == "project" and s.key in written and info["value"] == info["default"]
            changed = missing or (origin != "built-in default" and not from_init)
        # one row per deploy environment or remote data source, so each is readable
        lines = settings_sections.OWNER_ONLY[s.key].lines(info["value"]) if s.key in settings_sections.OWNER_ONLY else []
        out += [Row(places.place_of(s.key, s.group), s.key, v, default, "restart" if s.restart else "live",
                    "missing" if missing else origin, s.help, changed, entry(s, info)) for v in lines or [value]]
    return out, skipped, cfg


def full_table(own: list[Row]) -> str:
    # long values are cut to fit; `koi get config KEY` prints one whole
    cut = [(r.key, textfmt.clip(r.value, 48), textfmt.clip(r.default, 24), r.applies, r.origin) for r in own]
    return textfmt.table(["KEY", "VALUE", "DEFAULT", "APPLIES", "ORIGIN"], cut, right=[], shrink=[1, 2])


def _what(text: str) -> str:
    words = text.split()
    return " ".join(words[:WHAT_WORDS]) + ("..." if len(words) > WHAT_WORDS else "")


def short_table(own: list[Row]) -> str:
    heads = ["SETTING", "VALUE", "DEFAULT"]
    body = [[r.key, textfmt.clip(r.value, 48), textfmt.clip(r.default, 24)] for r in own]
    flex = None
    if textfmt.width() >= WIDE:
        heads += ["WHERE", "WHAT"]
        flex = 4
        for line, r in zip(body, own):
            line += [r.origin, _what(r.what)]
    return textfmt.table(heads, body, flex=flex, right=[], shrink=[1, 2])


def _wrapped(line: str, indent: str) -> str:
    return textwrap.fill(line, textfmt.width(), initial_indent=indent, subsequent_indent=indent + "  ",
                         break_on_hyphens=False)


def _block(place: str, own: list[Row], cfg, short: bool) -> str:
    """One place under its heading; "" in the short view when there is nothing to show."""
    table = short_table if short else full_table
    body = table(own) if own else "" if short else places.EMPTY_NOTE.get(place, "none shown")
    if place == "gates" and cfg is not None:
        gates = places.gate_lines(cfg.workflow)
        if gates or not short:
            gates = gates or ["no approve stage in this workflow (docs/workflow.md)"]
            body = "\n".join([x for x in (body, "Approval gates:") if x] + [_wrapped(g, "  ") for g in gates])
    if place == "rules" and cfg is not None:
        from koi.commands.rule_cmd import rules_table

        body = rules_table(cfg) or body
    return f"{_wrapped(places.heading(place), '')}\n{body}" if body else ""


def _select(project: str | None, group: str | None, place: str | None, all_rows: bool) -> tuple[list[Row], list[Row], bool, object]:
    """(rows of the group and place, those to show, whether project settings were left out, the project's config).
    A group or a place is a precise question: all its rows."""
    every, skipped, cfg = rows(project, group)
    if place:
        every = [r for r in every if r.place == place]
    shown = every if all_rows or place or group else [r for r in every if r.changed]
    return every, shown, skipped, cfg


def entries(project: str | None, group: str | None, place: str | None, all_rows: bool) -> tuple[list[dict], bool]:
    """The settings `render` shows as plain data, and whether project settings were left out."""
    _, shown, skipped, _ = _select(project, group, place, all_rows)
    return list({r.key: r.entry for r in shown}.values()), skipped


def render(project: str | None, group: str | None, place: str | None, all_rows: bool,
           named: str | None = None) -> tuple[str, bool]:
    """(the text, whether project settings were left out).
    `named`: the project given with -p, repeated in the hint."""
    every, shown, skipped, cfg = _select(project, group, place, all_rows)
    if group:  # one group is a plain table, without place headings
        return full_table(every), skipped
    short = not (all_rows or place)
    blocks = [_block(p, [r for r in shown if r.place == p], cfg, short)
              for p in ([place] if place else places.PLACES)]
    hidden = len(every) - len(shown)
    if hidden:
        flag = f"-p {named} " if named else ""
        blocks.append(f"{hidden} more at default: koi {flag}get config -a")
    return "\n\n".join(b for b in blocks if b), skipped
