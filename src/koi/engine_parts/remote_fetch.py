"""RemoteFetchMixin: fetch the copies of `data.remote` on the host (T-497).

The commands use the owner's keys, so they never run through a runner; agents only get a copy of the result
(`koi.mounts.for_run`). It needs no AI, so like deploys it goes on while koi is paused or waits for tokens.
State and folders: `koi.remote_data`; the detached command: `koi.deploy_process`.

Runs are prepared (`start_run`) and copies are swapped (`remote_data_tick`) on the same engine thread, one after the
other, so a swap can never happen while a run copies `current/`; no lock is needed.
"""
from __future__ import annotations

from koi import deploy_process as process
from koi import mount_copy, push_text, remote_data, remote_data_jobs
from koi.remote_data_config import RemoteData

STEP = "fetch"
START_GRACE_S = 30  # a command without a pid file after this long never started


class RemoteFetchMixin:
    _remote_data_error: str | None = None  # last error reported, so a lasting one is logged once

    def remote_data_tick(self) -> None:
        """Follow the running fetch, or start the next one that is due. Never raises, never waits for a command."""
        try:
            self._remote_data_step()
            self._remote_data_error = None
        except Exception as e:  # noqa: BLE001 - remote data never stops the loop
            text = f"{type(e).__name__}: {e}"[:300]
            if text != self._remote_data_error:
                self._remote_data_error = text
                try:
                    self.store.event("remote_data_error", self._remote_redact(text))
                except Exception:  # noqa: BLE001
                    pass

    def _remote_data_step(self) -> None:
        sources, seen = self.cfg.remote_data, remote_data.known(self.store)
        if not sources and not seen:
            return
        running = [n for n in seen if self._remote_running(n)]
        for name in seen:
            if name in running:
                continue
            folder = remote_data.source_dir(self.cfg.name, name)
            if name in sources:
                remote_data.repair(folder)
            else:
                remote_data.forget(self.store, name, folder)
        remote_data.set_known(self.store, [*sources, *(n for n in running if n not in sources)])
        if not running:
            self._remote_next(sources)

    def _remote_next(self, sources: dict[str, RemoteData]) -> None:
        """Start one fetch: a person's request first, else the source that waited longest."""
        ready = []
        for source in sources.values():
            state = remote_data.load(self.store, source.name)
            req = remote_data.pending_request(self.store, source.name, state)
            if remote_data.due(source, state, bool(req)):
                ready.append((not req, state.get("started") or "", source, state, req))
        if ready:
            _, _, source, state, req = min(ready, key=lambda r: r[:2])
            self._remote_start(source, state, req)

    def _remote_start(self, source: RemoteData, state: dict, req: dict | None) -> None:
        # Saved before anything starts: a koi that ends here does not try again before `every_hours`.
        state.update(state="running", started=remote_data.now().isoformat(), finished=None, duration_s=None,
                     result="", output="", timeout_min=source.timeout_min, swapping=False)
        if req:
            state["request"] = req["id"]
        remote_data.save(self.store, source.name, state)
        try:
            new, run = remote_data.make_folders(remote_data.source_dir(self.cfg.name, source.name))
            env = {**process.host_env(remote_data.env_file_names()), "KOI_DATA_DIR": str(new)}
            process.start(run, STEP, source.run, self.cfg.repo, env)
        except Exception as e:  # noqa: BLE001 - e.g. disk full
            self._remote_finish(source.name, state, f"could not start: {e}")

    def _remote_running(self, name: str) -> bool:
        """Look at a running fetch: still running, or keep its result. Also follows one started before a restart."""
        state = remote_data.load(self.store, name)
        if state.get("state") != "running":
            return False
        folder = remote_data.source_dir(self.cfg.name, name)
        run, elapsed = folder / "run", remote_data.seconds_since(state.get("started"))
        code = 0 if state.get("swapping") else process.exit_code(run, STEP)
        if code is None and process.running(run, STEP):
            if elapsed <= state["timeout_min"] * 60:
                return True
            process.stop(run, STEP)
            self._remote_finish(name, state, f"timed out after {state['timeout_min']} min")
            return False
        if code is None:
            code = process.exit_code(run, STEP)  # it may have ended between the two looks
        if code is None:
            if process.pid(run, STEP) is None and elapsed < START_GRACE_S:
                return True  # just started
            self._remote_finish(name, state, "interrupted (the machine or koi's service restarted, or the process "
                                             "was killed)")
        elif code != 0:
            self._remote_finish(name, state, f"exit code {code}")
        elif not state.get("swapping") and not remote_data.has_files(folder / "new"):
            self._remote_finish(name, state, "the command wrote no files into $KOI_DATA_DIR")
        else:
            state["swapping"] = True  # saved first: after a crash the swap is finished, not judged again
            remote_data.save(self.store, name, state)
            try:
                remote_data.swap(folder)
            except OSError as e:
                self._remote_finish(name, state, f"could not put the new copy in place: {e}")
            else:
                self._remote_finish(name, state)
        return False

    def _remote_redact(self, text: str) -> str:
        return process.redact(text, tuple(self.cfg.secrets.values()))

    def _remote_finish(self, name: str, state: dict, failure: str | None = None) -> None:
        """Keep the result: `failure` is the reason and leaves the last good copy as it is, None = a new copy."""
        folder = remote_data.source_dir(self.cfg.name, name)
        told = remote_data.open_failure(self.store, name, state) is not None  # a retry of a failure still in Needs you
        state.update(state="failed" if failure else "ok", open=bool(failure), swapping=False,
                     finished=remote_data.now().isoformat(),
                     duration_s=round(remote_data.seconds_since(state["started"]), 1))
        if failure is None:
            # the start, not now: koi may look at the result long after the command ended
            state.update(fetched=state["started"], result="fetched", failure=None)
            remote_data.save(self.store, name, state)
            self.store.event("remote_data", f"{name}: fetched")
            return
        state.update(result=" ".join(self._remote_redact(failure).split())[:500],
                     output=process.output_tail(folder / "run", STEP, tuple(self.cfg.secrets.values())))
        state["failure"] = {k: state[k] for k in ("result", "output", "finished")}
        mount_copy.discard([folder / "new"])
        try:
            remote_data.repair(folder)
        except OSError:
            pass  # tried again at the next tick
        remote_data.save(self.store, name, state)
        kept = "the last good copy stays in use" if state.get("fetched") else "there is no copy yet"
        text = f"{name}: {state['result']}; {kept}"
        self.store.event("remote_data_error", text + (f"\n{state['output']}" if state["output"] else ""))
        if not told and name in self.cfg.remote_data:
            # without the log end: it may hold personal data, and this can leave the machine (Telegram)
            koi = f"koi -p {self.cfg.name}"
            again = f"{koi} job run {remote_data_jobs.PREFIX}{name}"
            self.notify(f"{self.cfg.name}: fetching {name} failed: {state['result']}; {remote_data.kept_text(state)}\n"
                        f"Log: {koi} todo show {remote_data_jobs.TICKET} {remote_data_jobs.item_id(name)}. "
                        f"Again: {again}", kind="remote_data_failed",
                        short=push_text.fetch_failed(name, state["result"], again))
