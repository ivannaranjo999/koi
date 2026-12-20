"""Full-check job of Engine: check command, background start, resume, finish."""

from __future__ import annotations

import json
import shutil
from koi import gitops, routines
from koi.board import Ticket


class ChecksMixin:
    # ------------------------------------------------- full check (no AI)
    def _check_command(self) -> str:
        g = self.cfg.git
        cmd = (g.check_command or "").strip()
        if not cmd:  # auto: CI parity when the repo has CI, else the verify command
            from koi.ci import detect_ci
            try:
                found = detect_ci(self.cfg.repo).found
            except Exception:  # noqa: BLE001
                found = False
            cmd = "koi ci-check" if found else (g.verify_command or "").strip()
        return "" if cmd.lower() == "off" else cmd  # "off": no check job, merge always verifies

    def _start_check(self, t: Ticket) -> bool:
        """After the tester passes: run the full suite once, in koi, on the branch tip (background pool, no agent
        slot). False when there is nothing to run (no command, no branch): the caller passes the ticket on."""
        cmd, branch, repo = self._check_command(), t.meta.get("branch"), self.cfg.repo
        if not cmd or not branch or not gitops.ref_exists(repo, f"refs/heads/{branch}"):
            return False
        sha = gitops.git("rev-parse", f"refs/heads/{branch}", cwd=repo)
        tree = gitops.git("rev-parse", f"refs/heads/{branch}^{{tree}}", cwd=repo)
        self.store.set(f"check:{t.id}", json.dumps({"sha": sha, "tree": tree, "cmd": cmd, "tries": 0, "after": 0}))
        self.board.update(t.id, log="tester passed; koi runs the full check")
        self._decide("check", "started", f"full check `{cmd}` runs in koi after the tester passed (no AI, no agent slot)",
                     t.id, {"sha": sha[:12], "tree": tree[:12]})
        self.store.event("check", f"started on {sha[:12]}", t.id)
        self.resume_checks()
        return True

    def resume_checks(self) -> None:
        """Submit the pending full checks that are not running (also after a restart). Idempotent.

        At most `limits.max_checks` run at once (the others wait their turn, no AI is spent): checks that share
        the machine slow each other down until they time out. Each gets the merge verify's CPUs
        (`limits.verify_cpus`), not an agent container's."""
        import time as _time
        if self._runner_gate_closed():
            return  # Docker is broken: no new check runs until the probe opens the gate
        from koi import detect
        cap = max(1, int(getattr(self.cfg.limits, "max_checks", 1) or 1))
        cpus = detect.verify_cpu_count(self.cfg.limits.verify_cpus)
        for t in self.board.tickets():
            raw = self.store.get(f"check:{t.id}")
            if not raw or t.id in self._checks:
                continue
            if len(self._checks) >= cap:
                break
            try:
                st = json.loads(raw)
            except ValueError:
                self.store.set(f"check:{t.id}", None)
                continue
            if t.status != "testing":
                self.store.set(f"check:{t.id}", None)
                continue
            if _time.time() < float(st.get("after") or 0):
                continue
            g, runner, repo = self.cfg.git, self.runner, self.cfg.repo
            branch, cmd = t.meta.get("branch"), st["cmd"]
            if cmd.split()[:2] == ["koi", "ci-check"] and "--cpus" not in cmd.split():
                cmd = f"{cmd} --cpus {cpus}"  # shared by the CI versions, which run side by side
            timeout = (g.check_timeout_min or g.verify_timeout_min) * 60
            ws = self.cfg.runs_dir / f"check-{t.id}"
            sha = st["sha"]

            def job(ws=ws, branch=branch, cmd=cmd, timeout=timeout, sha=sha, tid=t.id, cpus=cpus):
                shutil.rmtree(ws, ignore_errors=True)
                try:
                    gitops.prepare_workspace(repo, ws, gitops.base_ref(repo, g.remote, g.work_branch), branch)
                    gitops.git("checkout", "-q", "--detach", sha, cwd=ws)
                    return runner.run_command(ws, cmd, timeout, name=f"check-{tid}", cpus=cpus)
                finally:
                    shutil.rmtree(ws, ignore_errors=True)

            if self.background.submit(f"check:{t.id}", job, label="full check", ticket_id=t.id):
                self._checks.add(t.id)

    def _finish_check(self, fin) -> None:
        tid = fin.ticket_id
        self._checks.discard(tid)
        raw = self.store.get(f"check:{tid}")
        if not raw:
            return
        st = json.loads(raw)
        t = self.board.get(tid)
        branch = t.meta.get("branch")
        tip = ""
        if branch and gitops.ref_exists(self.cfg.repo, f"refs/heads/{branch}"):
            tip = gitops.git("rev-parse", f"refs/heads/{branch}", cwd=self.cfg.repo)
        if t.status != "testing" or tip != st["sha"]:
            self.store.set(f"check:{tid}", None)
            self.store.event("check_stale", "branch moved or ticket left testing while the check ran; discarded", tid)
            return
        code, output = (1, f"the check could not run: {fin.error}") if fin.error is not None else fin.result
        if self._infra_command(code, output, tid):  # Docker, not the ticket: keep the marker, retry after the gate opens
            import time as _time
            st["after"] = _time.time() + 60
            self.store.set(f"check:{tid}", json.dumps(st))
            self.store.event("check", "could not start (Docker); retrying after the gate opens", tid)
            return
        if code == 124:  # timed out: the machine was busy or the check is too slow, not failing tests; no AI
            st["tries"] = int(st.get("tries") or 0) + 1
            mins = self.cfg.git.check_timeout_min or self.cfg.git.verify_timeout_min
            if st["tries"] >= 3:
                self.store.set(f"check:{tid}", None)
                self._needs_human(t, f"the full check timed out 3 times (limit {mins} min, git.check_timeout_min): "
                                     "a test may hang, or the check needs more time or CPUs (limits.verify_cpus)")
                return
            import time as _time
            st["after"] = _time.time() + 60
            self.store.set(f"check:{tid}", json.dumps(st))
            self.store.event("check", f"timed out after {mins} min, retrying without AI ({st['tries']}/3)", tid)
            self._decide("check", "timeout", f"full check timed out ({mins} min); retried later, not sent to the "
                         "programmer (no AI)", tid, {"tries": st["tries"]})
            return
        if code == 3:  # install failed (e.g. no network): infrastructure, not the ticket's fault
            st["tries"] = int(st.get("tries") or 0) + 1
            if st["tries"] >= 3:
                self.store.set(f"check:{tid}", None)
                self._needs_human(t, "the full check could not install its dependencies 3 times (exit 3)")
                return
            import time as _time
            st["after"] = _time.time() + 300
            self.store.set(f"check:{tid}", json.dumps(st))
            self.store.event("check", f"install failed (exit 3), retrying later ({st['tries']}/3)", tid)
            return
        if code in (4, 127) and st["cmd"].startswith("koi ci-check"):
            # parity not verified (a CI runtime or `koi` is missing here): not the ticket's fault; the merge verifies
            self.store.set(f"check:{tid}", None)
            why = "a CI runtime is missing" if code == 4 else "the check runner (python -m koi.ci_parity) is missing"
            self.store.event("check", f"parity not verified (exit {code})", tid)
            self._decide("check", "unverified", f"CI parity not verified ({why}); merge will run verify", tid,
                         {"exit": code})
            routines.report(self, "full_check", False, f"CI parity not verified ({why})", kind="unverified")
            self._pass(t, "tester", f"tests passed; CI parity not verified ({why}); merge verifies")
            return
        self.store.set(f"check:{tid}", None)
        n = self.store.get("check_seq")
        n = int(n or 0) + 1
        self.store.set("check_seq", str(n))
        if code == 0:
            from koi.ci_parity import COVERS_PREFIX
            covers: list[str] = []
            for line in reversed(output.splitlines()):
                if line.startswith(COVERS_PREFIX):
                    try:
                        covers = [str(c) for c in json.loads(line[len(COVERS_PREFIX):])]
                    except ValueError:
                        pass
                    break
            rec = {"tree": st["tree"], "cmd": st["cmd"], "n": n}
            if covers:
                rec["covers"] = covers
            self.store.set(f"check_result:{tid}", json.dumps(rec))
            self.store.event("check", f"passed (check {n})", tid)
            routines.report(self, "full_check", True, f"passed (check {n})")
            self._decide("check", "passed", f"full check passed on tree {st['tree'][:12]} (koi check {n})", tid,
                         {"n": n, "tree": st["tree"][:12]})
            self._pass(t, "tester", f"full check passed (koi check {n})")
            return
        self.store.event("check", f"failed (exit {code})", tid)
        self._decide("check", "failed", f"full check failed (exit {code}); back to the programmer", tid, {"exit": code})
        self._judge(tid, "reviewer", 0)
        tail = "\n".join(output.splitlines()[-200:])[-6000:]
        self.board.add_handoff(tid, "coordinator", (
            f"# {tid} · coordinator\n## The full check failed after the tester passed\n"
            f"Command: `{st['cmd']}` (exit {code}), run by koi on the branch tip {st['sha'][:12]}.\n\n"
            f"```\n{tail}\n```\n\n## Next step\nFix the failures; run the related tests yourself first.\n"))
        self._reject(self.board.get(tid), "tester", "full check failed")
