"""DeployMixin: run the deploys and health checks of `commands.deploy` on the host (T-461).

It watches refs instead of hooking into the merge code, because commits land in many ways (merge, group, hotfix, a
person's push). It needs no AI, so like merges it goes on while koi is paused or waits for tokens.
State and targets: `koi.deploys`; the detached commands: `koi.deploy_process`.
"""
from __future__ import annotations

import shutil
from pathlib import Path

from koi import deploy_process as process
from koi import deploys, gitops, paths, push_text
from koi.deploy_config import DeployEnv
from koi.release import ReleaseLock

START_GRACE_S = 30  # a command without a pid file after this long never started
HEALTH_GRACE_S = 15  # for the last health attempt


class DeployMixin:
    _deploy_error: str | None = None  # last error reported, so a lasting one is logged once

    def deploy_tick(self) -> None:
        """Follow the running deploy, or start the next one that is due. Never raises, never waits for a command."""
        try:
            self._deploy_step()
            self._deploy_error = None
        except Exception as e:  # noqa: BLE001 - a deploy never stops the loop
            text = f"{type(e).__name__}: {e}"[:300]
            if text != self._deploy_error:
                self._deploy_error = text
                try:
                    self.store.event("deploy_error", self._deploy_redact(text))
                except Exception:  # noqa: BLE001
                    pass

    def _deploy_step(self) -> None:
        envs, seen = self.cfg.deploy, deploys.known(self.store)
        if not envs and not seen:
            return
        running = [n for n in seen if self._deploy_running(n)]
        for name in seen:
            if name not in envs and name not in running:
                deploys.forget(self.store, name)
        deploys.set_known(self.store, [*envs, *(n for n in running if n not in envs)])
        for env in envs.values():
            if deploys.load(self.store, env.name).get("after") != env.after:
                self._deploy_baseline(env)
        if not running:
            self._deploy_next(envs)

    # ------------------------------------------------------------------ triggers
    def _deploy_target(self, env: DeployEnv) -> deploys.Target | None:
        """What a deploy would take now; None = cannot tell (git failed, or a release is being published)."""
        if env.after != "release":
            sha = self._base_sha()
            return deploys.Target(sha) if sha else None
        lock = ReleaseLock(self.cfg.release_lock_path, "deploy", (self.cfg.git.verify_timeout_min + 30) * 60)
        if lock.busy():  # its tag exists here before the push, and goes away again when the push fails
            return None
        try:
            target = deploys.release_target(self.cfg.repo)
        except gitops.GitError:
            return None
        return None if lock.busy() else target

    def _deploy_baseline(self, env: DeployEnv) -> None:
        """New environment, or a new `after`: what is there now counts as handled, so settings alone never deploy."""
        target = deploys.Target() if env.after == "manual" else self._deploy_target(env)
        if target is None:
            return  # next tick
        g = self.cfg.git
        if env.after != "manual" and gitops.has_remote(self.cfg.repo, g.remote):
            try:  # commits and tags that are already on the remote are not news either
                gitops.fetch_remote(self.cfg.repo, g.remote)
                target = self._deploy_target(env)
            except gitops.GitError:
                pass  # offline: what is known here has to do
            if target is None:
                return
        state = deploys.load(self.store, env.name)
        state.update(after=env.after, handled=target.sha, handled_tag=target.tag)
        deploys.save(self.store, env.name, state)

    def _deploy_next(self, envs: dict[str, DeployEnv]) -> None:
        """Start one deploy: a person's request first, else the environment that waited longest."""
        ready = []
        for env in envs.values():
            state = deploys.load(self.store, env.name)
            req = deploys.pending_request(self.store, env.name, state)
            if state.get("after") != env.after or (env.after == "manual" and not req):
                continue
            target = self._deploy_target(env)
            if target is not None and (req or deploys.due(env, state, target)):
                ready.append((not req, state.get("started") or "", env, state, target, req))
        if ready:
            _, _, env, state, target, req = min(ready, key=lambda r: r[:2])
            self._deploy_start(env, state, target, req)

    # ------------------------------------------------------------------ one deploy
    def _deploy_start(self, env: DeployEnv, state: dict, target: deploys.Target, req: dict | None) -> None:
        now = deploys.now().isoformat()
        ws = self.cfg.runs_dir / f"deploy-{env.name}"
        # Saved before anything starts: whatever happens from here on, this commit is not deployed twice.
        state.update(handled=target.sha, handled_tag=target.tag, state="running", step="deploy", sha=target.sha,
                     tag=target.tag, by=(req or {}).get("by") or env.after, started=now, step_started=now,
                     finished=None, duration_s=None, result="", output="", log=None, folder=None, ws=str(ws),
                     health=env.health, health_wait_s=env.health_wait_s, timeout_min=env.timeout_min)
        if req:
            state["request"] = req["id"]
        deploys.save(self.store, env.name, state)
        self.store.event("deploy_start", f"deploy-{env.name}: {target.label or 'nothing'} (by {state['by']})")
        try:
            if not target.sha:
                raise ValueError("there is no vX.Y.Z release tag yet")
            folder = deploys.new_folder(paths.deploys_dir(self.cfg.name), env.name)
            state.update(folder=str(folder), log=str(process.log_path(folder, "deploy")))
            deploys.save(self.store, env.name, state)
            for old in self.cfg.runs_dir.glob("deploy-*"):  # leftovers: only one deploy runs at a time
                shutil.rmtree(old, ignore_errors=True)
            gitops.prepare_workspace(self.cfg.repo, ws, target.sha, None)
            state["step_started"] = deploys.now().isoformat()  # the time limit is for the command, not the checkout
            deploys.save(self.store, env.name, state)
            process.start(folder, "deploy", env.run, ws, process.command_env(env.name, target.sha, target.tag))
        except Exception as e:  # noqa: BLE001 - e.g. disk full
            self._deploy_finish(env.name, state, f"could not start: {e}")

    def _deploy_running(self, name: str) -> bool:
        """Look at a running deploy: still running, or go on with its next step, or keep its result."""
        state = deploys.load(self.store, name)
        if state.get("state") != "running":
            return False
        step, elapsed = state["step"], deploys.seconds_since(state.get("step_started"))
        folder = Path(state["folder"]) if state.get("folder") else None
        if folder is None:  # koi ended before the command started
            self._deploy_finish(name, state, self._deploy_interrupted(step))
            return False
        code = process.exit_code(folder, step)
        if code is None and process.running(folder, step):
            health = step == "health"
            limit = state["health_wait_s"] + HEALTH_GRACE_S if health else state["timeout_min"] * 60
            if elapsed <= limit:
                return True
            process.stop(folder, step)
            self._deploy_finish(name, state, "deployed, but the health check failed: no answer in time" if health
                                else f"timed out after {state['timeout_min']} min")
            return False
        if code is None:
            code = process.exit_code(folder, step)  # it may have ended between the two looks
        if code is None:
            if process.pid(folder, step) is None and elapsed < START_GRACE_S:
                return True  # just started
            self._deploy_finish(name, state, self._deploy_interrupted(step))
        elif code != 0:
            self._deploy_finish(name, state, f"exit code {code}" if step == "deploy"
                                else f"deployed, but the health check failed: exit code {code}")
        elif step == "deploy" and state["health"]:
            return self._deploy_health(name, state, folder)
        else:
            self._deploy_finish(name, state)
        return False

    @staticmethod
    def _deploy_interrupted(step: str) -> str:
        what = "the deploy was interrupted, it may be half done" if step == "deploy" else \
            "deployed, but the health check was interrupted"
        return f"{what} (the machine or koi's service restarted, or the process was killed)"

    def _deploy_health(self, name: str, state: dict, folder: Path) -> bool:
        state.update(step="health", step_started=deploys.now().isoformat(), log=str(process.log_path(folder, "health")))
        deploys.save(self.store, name, state)
        try:
            process.start(folder, "health", state["health"], Path(state["ws"]),
                          process.command_env(name, state["sha"], state["tag"]), repeat_s=state["health_wait_s"])
            return True
        except OSError as e:
            self._deploy_finish(name, state, f"deployed, but the health check failed: could not start: {e}")
            return False

    def _deploy_redact(self, text: str) -> str:
        return process.redact(text, tuple(self.cfg.secrets.values()))

    def _deploy_finish(self, name: str, state: dict, failure: str | None = None) -> None:
        """Keep the result, then tell: `failure` is the reason, None = deployed (and healthy)."""
        what = deploys.label(state["sha"], state["tag"])
        if failure is None:
            result = f"deployed {what}" + (", healthy" if state["health"] else "")
            state.update(good_sha=state["sha"], good_tag=state["tag"])
        else:
            result = " ".join(self._deploy_redact(failure).split())[:500]
            if state.get("folder"):
                state["output"] = process.output_tail(Path(state["folder"]), state["step"],
                                                      tuple(self.cfg.secrets.values()))
        state.update(state="failed" if failure else "ok", open=bool(failure), result=result,
                     finished=deploys.now().isoformat(), duration_s=round(deploys.seconds_since(state["started"]), 1))
        deploys.save(self.store, name, state)
        shutil.rmtree(state["ws"], ignore_errors=True)
        self.store.event("deploy", f"deploy-{name}: {'failed' if failure else 'ok'}: {result}")
        if failure is None:
            self.notify(f"{self.cfg.name}: {name}: {result}", kind="deploy_ok", push=False)
            return
        lines = [f"{self.cfg.name}: deploy" + (f" of {what}" if what else "") + f" to {name} failed: {result}"]
        if state["output"]:
            lines.append(state["output"])
        if state["log"]:
            lines.append(f"Log: {state['log']}")
        again = f"koi -p {self.cfg.name} job run deploy-{name}"
        lines.append(f"koi does not try this commit again by itself. Again: {again}")
        self.notify("\n".join(lines), kind="deploy_failed", short=push_text.deploy_failed(name, result, again))
