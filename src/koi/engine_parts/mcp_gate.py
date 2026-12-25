"""MCP gate of Engine (T-369): no run starts against a down MCP server; background health checks; notices.

Probes run only in `self.background` (key `mcp:<server>`), never in the engine thread.
"""

from __future__ import annotations

from datetime import datetime, timezone

from koi import mcp as mcp_mod
from koi import mcp_health, mcp_probe, push_text
from koi.board import Ticket
from koi.mcp_health_cli import HINTS


class McpGateMixin:
    def _stage_mcp_names(self, stage) -> list[str]:
        if getattr(stage, "tool", None) == "command" or not getattr(stage, "mcp", None):
            return []
        return [s.name for s, _ in mcp_mod.servers_for_stage(self.cfg.mcp.parsed(), stage)]

    def _mcp_probe_submit(self, name: str, ticket_id: str | None = None) -> bool:
        key = f"mcp:{name}"
        if self.background.is_running(key):
            return False
        return self.background.submit(key, lambda: mcp_health.probe_server(self.cfg, name),
                                      label=f"MCP check {name}", ticket_id=ticket_id)

    def _mcp_once(self, kind: str, t: Ticket, name: str, msg: str) -> None:
        seen = self.__dict__.setdefault("_mcp_events", set())
        if (kind, t.id, name) not in seen:
            seen.add((kind, t.id, name))
            self.store.event(kind, msg, t.id)

    def mcp_ready(self, t: Ticket, role: str) -> bool:
        """True when every MCP server of the ticket's stage was checked recently and works."""
        try:
            names = self._stage_mcp_names(self._stage(t, role))
        except Exception:  # noqa: BLE001  a broken config is reported by start_run, not here
            return True
        if not names:
            return True
        data, cache_s, ready = mcp_health.load(self.store), self.cfg.mcp.health_cache_s, True
        for name in names:
            e = data.get(name)
            if not mcp_health.fresh(e, cache_s):
                self._mcp_probe_submit(name, t.id)
                self._mcp_once("mcp_checking", t, name, f"checking MCP server {name} before the run")
                self._hold("mcp_wait", f"koi checks the MCP server {name} before the run", t.id,
                           clears_when="when the server answers")
                ready = False
            elif e.get("status") == "down":
                if self.cfg.mcp.health_on_down == "fail":
                    hint = HINTS.get(e.get("error_kind") or "", "see `koi mcp status`")
                    self._needs_human(t, f"{name} is down: {e.get('error', '')}. Fix: {hint}. "
                                         "Then move the ticket back.")
                    return False
                self._mcp_once("mcp_down", t, name, f"MCP server {name} is down; the run waits")
                self._hold("mcp_wait", f"the MCP server {name} is down (koi mcp status)", t.id,
                           clears_when="when the server answers")
                ready = False
        return ready

    def _finish_mcp_probe(self, fin) -> None:
        name = fin.key.split(":", 1)[1]
        res = fin.result
        if fin.error is not None or not isinstance(res, mcp_probe.ProbeResult):
            res = mcp_probe.ProbeResult(server=name, status="down", error_kind="protocol",
                                        error=str(fin.error or "probe failed")[:300],
                                        checked_at=datetime.now(timezone.utc).isoformat())
        mcp_health.record(self.store, res)

    def mcp_health_tick(self) -> None:
        """Test requests, the interval check and down/recovered notices. Never raises."""
        try:
            for name in mcp_health.take_requests(self.store):
                self._mcp_probe_submit(name)
            servers = self.cfg.mcp.parsed()
            used: dict[str, list[str]] = {}
            for st in self.cfg.workflow.stages:
                for n in self._stage_mcp_names(st):
                    used.setdefault(n, []).append(st.id)
            interval = self.cfg.mcp.health_interval_min
            if interval > 0:
                data = mcp_health.load(self.store)
                for n in used:
                    if n in servers and not mcp_health.fresh(data.get(n), interval * 60):
                        self._mcp_probe_submit(n)
            for name, kind, e in mcp_health.take_notices(self.store):
                if name not in used:
                    continue
                if kind == "down":
                    hint = HINTS.get(e.get("error_kind") or "", "see `koi mcp status`")
                    self.notify(f"MCP server {name} is down ({e.get('error_kind')}): stages "
                                f"{', '.join(used[name])} wait. Fix: {hint}", kind="error",
                                short=push_text.mcp_down(name, str(e.get("error_kind") or ""), hint))
                else:
                    self.notify(f"MCP server {name} works again", short=push_text.mcp_up(name))
        except Exception as e:  # noqa: BLE001
            self.store.event("mcp_health", f"tick error: {type(e).__name__}: {e}")
