"""What a running Engine does when its project's settings change: re-read the file, hand the new values to what holds
a copy of them, prepare the work branch again, and wind a switched-off project down."""

from __future__ import annotations

from dataclasses import fields as dc_fields

from koi import config as config_mod, gitcore, gitremote, gitworkspace
from koi.board import Board


class LiveConfigMixin:
    # Fixed while koi runs: identity, paths and secrets (the runner kind is kept too, see reload_config).
    _CFG_KEEP = ("name", "repo", "dir", "state_dir", "secrets")

    def _cfg_stamp(self) -> int | None:
        try:
            return self.cfg.config_path.stat().st_mtime_ns
        except OSError:
            return None

    def reload_config(self) -> bool:
        """Re-read the project yaml when its mtime changed; keep the old config (and say so once) if it is broken.

        The Config object is updated in place, so whoever reads it sees the new values. A section object is replaced,
        so whoever keeps one (or a value copied out of it) must be told here: the runner and, through `on_reload`
        (set by the Supervisor), the budget.
        """
        stamp = self._cfg_stamp()
        if stamp is None or stamp == self._cfg_mtime:
            return False
        self._cfg_mtime = stamp  # one attempt per mtime: a broken file is reported once, not every tick
        try:
            new = config_mod.load(self.cfg.name, with_secrets=False)
        except Exception as e:
            self.notify(f"{self.cfg.name}: koi.yaml changed but is invalid ({type(e).__name__}); "
                        "keeping the previous settings", kind="error")
            return False
        kind, enabled = self.cfg.runner.kind, self.cfg.enabled
        for f in dc_fields(self.cfg):
            if f.name not in self._CFG_KEEP:
                setattr(self.cfg, f.name, getattr(new, f.name))
        if self.cfg.runner.kind != kind:
            self.cfg.runner.kind = kind
            self.notify(f"{self.cfg.name}: runner.kind changes need a restart (`koi down && koi up`)")
        if reconfigure := getattr(self.runner, "reconfigure", None):
            reconfigure(self.cfg.runner)  # runs already going keep their container
        self.board.statuses = Board.for_config(self.cfg).statuses  # the workflow may have changed
        if self.on_reload:
            self.on_reload()
        self.store.event("config_reload", self.cfg.name)
        self.notify(f"{self.cfg.name}: settings reloaded from koi.yaml")
        if self.cfg.enabled != enabled:
            self.notify(f"{self.cfg.name}: switched on again (project.enabled: true)" if self.cfg.enabled else
                        f"{self.cfg.name}: switched off (project.enabled: false): koi starts no new run; running "
                        "agents finish and their work is kept")
        return True

    def ensure_work_branch(self) -> None:
        """Create the work branch if it is missing: on the first tick, and again when the branches or the remote
        were changed. Never in a switched-off project."""
        if not self.cfg.enabled:
            return
        g = self.cfg.git
        wanted = (g.remote, g.work_branch, g.release_branch)
        if self._work_branch_checked == wanted:
            return
        self._work_branch_checked = wanted
        remote = g.remote if gitremote.has_remote(self.cfg.repo, g.remote) else None
        try:
            gitworkspace.ensure_work_branch(self.cfg.repo, remote, g.work_branch, g.release_branch)
        except gitcore.GitError as e:
            self.notify(f"could not prepare work branch {g.work_branch}: {e}", kind="error")

    def switched_off_steps(self, phase: str) -> list[tuple]:
        """`tick_steps` of a project with `project.enabled: false`: only what brings the agents and merge tests that
        are already going to their end, and what notices that it was switched on again."""
        if phase == "before":
            return [(self.reload_config, "reloading config"),
                    (self.ensure_work_branch, "updating in-flight branches"),  # it may just have been switched on
                    (self.stop_by_person, "stopping agents"),
                    (self.check_runs, "checking runs"),
                    (self.poll_background, "finishing merges")]
        return [(self.watch_runs, None), (self.update_state, None)]

    def nothing_going(self) -> bool:
        """No agent runs and no background job or merge is left to finish."""
        return not (self.store.active_runs() or self._merges or self._refreshing or self.background.running())
