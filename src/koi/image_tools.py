"""Which agent CLIs the agent image needs, derived from config (pure where possible, no docker calls).

The image's `koi.tools` label says what it has; the config (`tool`, `fallback_tool`, every stage's `tool`) says what
it needs. A rebuild uses the union, so a tool is never dropped."""
from __future__ import annotations

from koi import config as config_mod
from koi.runners.docker import IMAGE_TOOLS, parse_tools

CLI_OF = {"local-ai": "codex"}  # executors that run on another tool's CLI


def label_tools(label: str | None) -> list[str]:
    """Tools named by a `koi.tools` label; a missing or unknown label means claude only (the Dockerfile default)."""
    try:
        return parse_tools(label or None) or ["claude"]
    except ValueError:
        return ["claude"]


def _ordered(names) -> list[str]:
    have = set(names)
    return [t for t in IMAGE_TOOLS if t in have]


def label_valid(label: str | None) -> bool:
    """A `koi.tools` label koi can read (otherwise a rebuild keeps the old call: Dockerfile default)."""
    try:
        return bool(parse_tools(label or None))
    except ValueError:
        return False


def config_tools(cfg) -> list[str]:
    """Every tool a project config names: `tool`, `fallback_tool` and each stage's `tool` (repeats possible)."""
    names = [cfg.tool, getattr(cfg, "fallback_tool", "")]
    names += [getattr(s, "tool", None) for s in getattr(getattr(cfg, "workflow", None), "stages", [])]
    return [n for n in names if n]


def tools_for(cfg) -> list[str]:
    """Image tools one project config needs (`command`, `human` and unknown executors need none; `local-ai` needs codex)."""
    return _ordered(CLI_OF.get(n, n) for n in config_tools(cfg))


def needed_tools(cfgs, label: str | None) -> list[str]:
    """Union of what the enabled configs need and what the image already has, in IMAGE_TOOLS order."""
    names = set(label_tools(label))
    for cfg in cfgs:
        if getattr(cfg, "enabled", True):
            names.update(tools_for(cfg))
    return _ordered(names)


def build_tools(label: str | None, chosen: list[str]) -> list[str]:
    """Tools for a `koi run image` without `--tools`: `chosen` (executor names) plus what the enabled projects
    need. `label` is None only when there is NO image: then nothing else is added, and claude only when nothing is
    named. An existing image ("" = one without the label) keeps every tool it has."""
    cfgs = load_configs()
    names = {CLI_OF.get(n, n) for n in chosen}
    if label is None:
        needed = [t for c in cfgs if getattr(c, "enabled", True) for t in tools_for(c)]
        return _ordered(names.union(needed)) or ["claude"]
    return _ordered(names.union(needed_tools(cfgs, label)))


def load_configs() -> list:
    """Every project config on this machine (one that fails to load is skipped)."""
    cfgs = []
    for name in config_mod.projects():
        try:
            cfgs.append(config_mod.load(name))
        except Exception:
            continue
    return cfgs


def configured_tools(label: str | None = None) -> list[str]:
    """`needed_tools` over every project on this machine."""
    return needed_tools(load_configs(), label)


def pinned(image: str) -> bool:
    """Whether a project that uses this image wants the Dockerfile's tool versions (projects share images: one is enough)."""
    from koi import project_image

    return any(c.runner.tool_versions == "pinned" and image in (c.runner.image, project_image.base_of(c.runner.image))
               for c in load_configs())


def missing_tools(label: str | None, needed: list[str]) -> list[str]:
    """Needed tools the image (by its label) does not have."""
    have = set(label_tools(label))
    return [t for t in needed if t not in have]


def build_hint(tools: list[str]) -> str:
    return f"koi run image --tools {','.join(tools)}"


def missing_text(missing: list[str], needed: list[str]) -> str:
    """One sentence for doctor and the dashboard: which tool is missing and the full command."""
    return f"agent image lacks {', '.join(missing)} (set in config): run `{build_hint(needed)}`"
