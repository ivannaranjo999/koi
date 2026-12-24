"""Which AI tool a new project gets: the flag, else one question, else what this machine has.

Used by `koi init`, `koi project add`, `koi project new` and `koi system tool`. Nothing here writes a file. The only network call asks the
`local-ai` server for its model list; no key is sent or shown."""

from __future__ import annotations

import shutil
from typing import Any, Callable

from koi import config as config_mod
from koi import executors, local_ai, local_probe, prompt

PROBE_TIMEOUT = 1  # seconds: `koi init` must not hang on a server that is not there
SHOWN_MODELS = 10

Which = Callable[[str], "str | None"]
Probe = Callable[[str], "list[str]"]


def _which(binary: str) -> str | None:
    return shutil.which(binary)


def _probe(url: str) -> list[str]:
    """Model names of the server at `url`; raises when none answers."""
    return local_probe.list_models(url, timeout=PROBE_TIMEOUT)


def choices() -> list[str]:
    return executors.project_names()


def _models(url: str, probe: Probe | None) -> list[str] | None:
    """The server's models, None when no OpenAI-compatible server answers (any error counts as no)."""
    try:
        return [n for n in (probe or _probe)(url) if n.isprintable()]  # shown in a terminal
    except Exception:  # noqa: BLE001 - detection must never stop setup
        return None


def parse_names(text: str) -> list[str]:
    """`codex,claude` -> ["codex", "claude"]; raises ValueError for a tool koi does not know."""
    names = list(dict.fromkeys(n.strip().lower() for n in text.split(",") if n.strip()))
    for name in names:
        if name not in choices():
            raise ValueError(f"unknown AI tool {name!r}; koi knows {', '.join(choices())}")
    return names


def detected(which: Which | None = None, probe: Probe | None = None, url: str | None = None) -> list[str]:
    """The choices this machine has: their CLI is on PATH; for `local-ai` its server answers (codex alone is not enough)."""
    def here(tool: str) -> bool:
        if tool == local_ai.TOOL:
            return _models(url or local_ai.LocalConfig().base_url, probe) is not None
        return bool((which or _which)(executors.get(tool).needs.binary))

    return [t for t in choices() if here(t)]


def suggest(found: list[str]) -> str | None:
    """The tool to propose out of `found`: claude first, never one koi cannot run (gemini)."""
    usable = [t for t in found if t in choices()]
    return executors.DEFAULT if executors.DEFAULT in usable else next(iter(usable), None)


def default(found: list[str], machine: str = "") -> str:
    """`machine` is the setting `new_project_tool`."""
    return machine or suggest(found) or executors.DEFAULT


def ask(found: list[str], preset: str, input_fn=None, what: str = "this project") -> str:
    names = choices()
    here = f"found here: {', '.join(found)}" if found else "none found here"
    while True:
        answer = prompt.ask(f"AI tool for {what}: {', '.join(names)} ({here})", preset, input_fn).lower()
        if answer in names:
            return answer
        print(f"  please answer one of: {', '.join(names)}")


def local_settings(model: str = "", url: str = "", machine: dict | None = None, asking: bool = False,
                   probe: Probe | None = None, input_fn=None) -> dict[str, str]:
    """The project's own `local:` values. `machine` is `defaults.local` of config/koi.yaml: a value it already has is
    not repeated. Raises ValueError for a bad address, or when no model is named and nobody can be asked."""
    base = local_ai.build(machine)
    url = local_ai.build({"base_url": url or base.base_url}).base_url
    model = model or base.model.strip()
    if not model and not asking:
        raise ValueError("local-ai needs a model: add --local-model NAME (e.g. qwen2.5-coder:14b), "
                         "or choose another tool with --tool")
    if not model:
        names = _models(url, probe)
        if names is None:
            print(f"  No server answers at {url} yet (another address: --local-url, or later the setting local.base_url).")
        elif names:
            print("  Models on your server: " + ", ".join(names[:SHOWN_MODELS]))
        while not model:
            model = prompt.ask("Model for local-ai", names[0] if names else "", input_fn)
    values = {"base_url": url, "model": model}
    return {k: v for k, v in values.items() if (machine or {}).get(k) != v}


def resolve(args: Any, asking: bool) -> tuple[str, dict[str, str] | None]:
    """(tool, its `local:` values) from the flags, a question or the default. The answers are put back into `args`, so
    a second call asks nothing. Raises ValueError before anything is created."""
    tool, model, url = (str(getattr(args, k, None) or "").strip() for k in ("tool", "local_model", "local_url"))
    gcfg = config_mod.load_global()
    machine = gcfg.defaults.get("local")
    if not tool and (model or url):
        tool = local_ai.TOOL
    if tool and tool not in choices():
        raise ValueError(f"unknown AI tool {tool!r}; koi knows {', '.join(choices())}")
    if not tool and not asking and gcfg.new_project_tool:
        tool = gcfg.new_project_tool
    if not tool:
        found = detected(url=local_ai.build(machine).base_url)
        tool = default(found, gcfg.new_project_tool)
        if asking:
            tool = ask(found, tool)
    local = None
    if tool == local_ai.TOOL:
        local = local_settings(model, url, machine, asking)
        args.local_model, args.local_url = local.get("model") or model, local.get("base_url") or url
    elif model or url:
        raise ValueError(f"--local-model and --local-url are only for --tool {local_ai.TOOL}")
    args.tool = tool
    return tool, local
