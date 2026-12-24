"""The AI tool a project added from the dashboard gets.

The dashboard may run in a container that sees only `~/.koi`, so the supervisor looks for the tools on the host and
puts them into state.json (`ai_tools`); the dashboard offers them, checks the answer and sends it back in the request
file. The two may run different koi versions: every key is optional on both sides. The choice itself is `first_tool`."""

from __future__ import annotations

import sys
import threading
import time
from typing import Any

from koi import config as config_mod
from koi import first_tool, local_ai

SCAN_SECONDS = 300
NO_MODEL = "local-ai needs a model, e.g. qwen2.5-coder:14b"


def _machine() -> tuple[str, dict | None]:
    """(setting `new_project_tool`, `defaults.local`); empty when config/koi.yaml cannot be read."""
    try:
        gcfg = config_mod.load_global()
        local = gcfg.defaults.get("local")
        local_ai.build(local)
        return gcfg.new_project_tool, local
    except Exception:  # noqa: BLE001 - a broken setting is reported elsewhere; it must not stop koi or the page
        return "", None


def _names(value: Any) -> list[str] | None:
    """A list from state.json, reduced to the tools this koi knows; None when it is not there."""
    return [t for t in value if t in first_tool.choices()] if isinstance(value, list) else None


# --------------------------------------------------------------- supervisor (host)
class ToolScan:
    """The tools found on this machine, looked up on a thread: a server that does not answer must not delay a tick."""

    def __init__(self) -> None:
        self.found: list[str] | None = None  # None: not looked yet
        self._thread: threading.Thread | None = None
        self._last: float | None = None

    def refresh(self) -> None:
        """Start a scan when the last one is older than SCAN_SECONDS; never waits for it."""
        now = time.monotonic()
        if (self._thread and self._thread.is_alive()) or (self._last is not None and now - self._last < SCAN_SECONDS):
            return
        self._last = now
        url = local_ai.build(_machine()[1]).base_url
        self._thread = threading.Thread(target=self._scan, args=(first_tool._which, first_tool._probe, url),
                                        name="koi-ai-tools", daemon=True)
        self._thread.start()

    def _scan(self, which, probe, url: str) -> None:
        try:
            self.found = first_tool.detected(which, probe, url)
        except Exception as e:  # noqa: BLE001 - the last result stays
            print(f"[koi] looking for AI tools failed: {e}", file=sys.stderr, flush=True)

    def state(self) -> dict:
        """The part of state.json; nothing before the first scan ended."""
        found = self.found
        if found is None:
            return {}
        return {"ai_tools": {"detected": found, "default": first_tool.default(found, _machine()[0]),
                             "choices": first_tool.choices()}}

    def for_request(self, req: dict) -> dict:
        """`tool` and `local` for `projects.init_project` / `new_project`. A request without `tool` (an older
        dashboard) gets the default of this machine. Raises ValueError before anything is created."""
        choice = {k: str(req.get(k) or "").strip() for k in ("tool", "local_model", "local_url")}
        setting, machine = _machine()
        if not choice["tool"] and not choice["local_model"] and not choice["local_url"]:
            found = self.found
            if found is None:  # before the first scan: only what needs no network
                found = first_tool.detected(probe=_no_probe)
            choice["tool"] = first_tool.default(found, setting)
        return _checked(choice, machine)


def _no_probe(url: str) -> list[str]:
    raise OSError("not asked")


def _checked(choice: dict[str, str], machine: dict | None) -> dict:
    tool, model, url = choice["tool"], choice["local_model"], choice["local_url"]
    tool = tool or local_ai.TOOL  # only a model or an address was named
    if tool not in first_tool.choices():
        raise ValueError(f"unknown AI tool {tool!r}; koi knows {', '.join(first_tool.choices())}")
    if tool != local_ai.TOOL:
        if model or url:
            raise ValueError(f"a local model and server address are only for {local_ai.TOOL}")
        return {"tool": tool, "local": None}
    if not model.isprintable():
        raise ValueError("the model name must be one line of text")
    if not model and not local_ai.build(machine).model.strip():
        raise ValueError(NO_MODEL)
    return {"tool": tool, "local": first_tool.local_settings(model, url, machine)}


def done_text(what: str, name: str, tool: str) -> str:
    return f"{what} project {name} with {tool}. To check the tool and its login, run `koi doctor`."


# ------------------------------------------------------- dashboard (maybe in a container)
def offer(state: dict) -> dict:
    """What the forms show. `detected` is None when the supervisor did not say (older koi, or its first seconds)."""
    raw = state.get("ai_tools")
    raw = raw if isinstance(raw, dict) else {}
    setting, machine = _machine()
    choices = _names(raw.get("choices")) or first_tool.choices()
    found = _names(raw.get("detected"))
    default = setting or raw.get("default")
    local = local_ai.build(machine)
    return {"detected": found, "choices": choices,
            "default": default if default in choices else first_tool.default(found or []),
            "local": {"base_url": local.base_url, "model": local.model}}


def check_choice(tool: str | None, model: str | None, url: str | None) -> dict[str, str]:
    """The keys to put into the request file. Raises ValueError with a sentence for the form."""
    choice = {"tool": tool or "", "local_model": model or "", "local_url": url or ""}
    if not any(choice.values()):
        return {}  # the supervisor takes the default of its machine
    choice["tool"] = _checked(choice, _machine()[1])["tool"]
    return {k: v for k, v in choice.items() if v}
