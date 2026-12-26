"""Idle work of Engine: outcome/health/idea scans, sweeps, idle jobs."""

from __future__ import annotations

import datetime as dt
import json
import shutil
import time
import traceback
from typing import Any

from koi import autoideas, idea_skips
from koi import sweep as sweep_mod
from koi import overhead
from koi import brain as brain_mod
from koi import conflicts, gitops, jobs, push_text, routines
from koi.board import Board, Ticket
from koi.store import Store


class IdleMixin:
    # ------------------------------------------------------------- idle work
    def _idle_work(self) -> None:
        """Work that costs no AI tokens and runs only while paused with no agent active: idea scan, test sweeps."""
        if not self.is_paused() or self.store.active_runs():
            return
        self._scan_health()
        self._scan_ideas()
        if not self.cfg.sweep.enabled:
            return
        try:
            self._sweeps()
        except Exception as e:  # idle work must never stop the loop
            self.store.event("sweep_error", f"sweep failed: {e}")
            routines.report(self, "test_sweep", False, f"sweep failed: {e}")

    def _scan_outcomes(self) -> None:
        """Every tick, paused or not: refresh the routine-outcome alerts (T-305) in the stored health scan so
        `koi status` and the dashboard show "full check not running: <why>" without waiting for the paused-only
        doctor scan. Store reads only (no doctor, no docker). Doctor alerts already stored are kept. A new alert
        files a koi-repo ticket. Never raises."""
        try:
            limit = max(1, int(getattr(self.cfg.auto_ideas, "outcome_streak", 3)))
            fresh = autoideas.outcome_alerts(self.store, limit)
            cached = autoideas.cached_alerts(self.store)
            old = [a for a in cached if str(a.get("key", "")).startswith("outcome:")]
            if fresh == old:
                return
            keep = [a for a in cached if not str(a.get("key", "")).startswith("outcome:")]
            self.store.set(autoideas.HEALTH_KEY, json.dumps(keep + fresh))
            known = {a.get("key") for a in old}
            if self.cfg.auto_ideas.enabled and autoideas.is_koi_project(self.cfg):
                self.file_ideas([autoideas.health_finding(a) for a in fresh if a["key"] not in known])
        except Exception as e:
            self.store.event("idea_error", f"outcome scan failed: {e}")

    def _scan_health(self) -> None:
        """koi's own problems (doctor checks) become alerts, stored for `koi status` and the dashboard, at most
        once an hour. Only the koi project's own repo gets tickets for them (T-267). Never raises."""
        try:
            now = dt.datetime.now(dt.timezone.utc)
            last = self.store.get("health_scan_t")
            if last and (now - dt.datetime.fromisoformat(last)).total_seconds() < autoideas.SCAN_INTERVAL_S:
                return
            self.store.set("health_scan_t", now.isoformat())
            alerts = autoideas.health_alerts(self.cfg)
            alerts += autoideas.outcome_alerts(self.store, getattr(self.cfg.auto_ideas, "outcome_streak", 3))
            self.store.set(autoideas.HEALTH_KEY, json.dumps(alerts))
            if alerts and self.cfg.auto_ideas.enabled and autoideas.is_koi_project(self.cfg):
                self.file_ideas([autoideas.health_finding(a) for a in alerts])
        except Exception as e:
            self.store.event("idea_error", f"health scan failed: {e}")

    def _scan_ideas(self) -> None:
        """File ideas from the project's own signals (brain warnings, stuck tickets, expensive runs, conflict
        hot spots), at most once an hour. Pure code; never raises."""
        if not self.cfg.auto_ideas.enabled:
            return
        now = dt.datetime.now(dt.timezone.utc)
        try:
            last = self.store.get("ideas_scan_t")
            if last and (now - dt.datetime.fromisoformat(last)).total_seconds() < autoideas.SCAN_INTERVAL_S:
                return
            self.store.set("ideas_scan_t", now.isoformat())
            tickets = self.board.tickets()
            findings: list[autoideas.Finding] = []
            for name, fn in (("brain", lambda: self._brain_signals(now)),
                             ("stuck", lambda: autoideas.stuck_findings(tickets, dt.datetime.now())),
                             ("overhead", lambda: self._overhead_signals(tickets)),
                             ("conflicts", self._conflict_signals)):
                try:
                    findings += fn()
                except Exception as e:  # one broken source must not hide the others
                    self.store.event("idea_error", f"{name} scan failed: {e}")
            self.file_ideas(findings)
        except Exception as e:
            self.store.event("idea_error", f"idea scan failed: {e}")

    def _brain_signals(self, now: dt.datetime) -> list[autoideas.Finding]:
        bd, limit = self.cfg.brain_dir, self.cfg.brain.max_note_lines
        oversize = [f.stem for f in sorted(bd.glob("*.md")) if not brain_mod.is_append_only(f.stem)
                    and brain_mod.size_warning(f.read_text(), limit)] if bd.is_dir() else []
        pend = self.cfg.brain_pending_dir
        stale = []
        if pend.is_dir():
            for d in sorted(pend.iterdir()):
                days = int((now.timestamp() - d.stat().st_mtime) // 86400)
                if d.is_dir() and days > autoideas.STUCK_DAYS:
                    stale.append((d.name, days))
        return autoideas.brain_findings(oversize, brain_mod.broken_links(bd), stale)

    def _overhead_signals(self, tickets: list) -> list[autoideas.Finding]:
        since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=14)).isoformat()
        rows = self.store.db.execute("SELECT id, ticket_id, role, cost_usd FROM runs WHERE status != 'running' "
                                     "AND started_at >= ?", (since,)).fetchall()
        runs = [{"id": r[0], "ticket_id": r[1], "role": r[2], "cost": r[3]} for r in rows]
        return autoideas.overhead_findings(runs, tickets)

    def _conflict_signals(self) -> list[autoideas.Finding]:
        """Conflict files of the last CONFLICT_DAYS days. A file whose refactor idea is done only counts
        conflicts recorded after that ticket was last updated, so a done idea is not filed again."""
        since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=autoideas.CONFLICT_DAYS)).isoformat()
        rows = self.store.db.execute("SELECT ts, message FROM events WHERE kind = 'conflict' AND ts >= ? "
                                     "AND message LIKE 'resolution=%files=%'", (since,)).fetchall()
        closed: dict[str, dt.datetime] = {}
        for t in self.board.tickets():
            if t.status == "done" and autoideas.is_autogenerated(t.title) and "idea-id: conflicts:hotspot:" in t.body:
                f = t.body.split("idea-id: conflicts:hotspot:", 1)[1].split("\n", 1)[0].strip()
                try:  # `updated` is local naive time (board.now_str); astimezone() reads it as local
                    closed[f] = dt.datetime.fromisoformat(str(t.meta.get("updated")).strip()).astimezone(dt.timezone.utc)
                except ValueError:
                    pass
        files = []
        for ts, m in rows:
            part = m.split(" files=", 1)[1].split(" ", 1)[0]
            when = dt.datetime.fromisoformat(ts)  # store.utcnow: aware UTC
            when = (when if when.tzinfo else when.replace(tzinfo=dt.timezone.utc)).replace(second=0, microsecond=0)
            files.append([x for x in part.split(",") if x and not (x in closed and when <= closed[x])])
        return autoideas.hotspot_findings(files)

    def _sweeps(self) -> None:
        g, sc = self.cfg.git, self.cfg.sweep
        command = g.verify_command
        if not command:
            from koi import detect
            command = detect.detect_verify(self.cfg.repo)
        if not command:
            if self.store.get("sweep_no_command") != "1":
                self.store.set("sweep_no_command", "1")
                self.store.event("sweep_skipped", "no test command (set commands.verify): sweeps skipped")
                routines.report(self, "test_sweep", True, "skipped: no test command (set commands.verify)")
            return
        self.store.set("sweep_no_command", None)
        if self._merges or self._release_job:  # they go first: both need the CPUs
            return
        if self._sweep_jobs:  # queued, running, or finished but not yet recorded by poll_background
            return
        for branch in dict.fromkeys([g.work_branch, g.release_branch]):
            if not self.is_paused() or self.store.active_runs():
                return
            ref = gitops.base_ref(self.cfg.repo, g.remote, branch)
            if not gitops.ref_exists(self.cfg.repo, ref):
                continue
            sha = gitops.git("rev-parse", ref, cwd=self.cfg.repo)
            last = (self.store.recent_sweeps(branch, 1) or [None])[0]
            err_key = f"sweep_error_ts:{branch}"
            # within interval_h: skip the sha swept last, and back off after a failed attempt;
            # a new commit on the branch is swept right away
            stamps = [x for x in (last["ts"] if last and last["sha"] == sha else None,
                                  self.store.get(err_key)) if x]
            if stamps:
                age = dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(max(stamps))
                if age < dt.timedelta(hours=sc.interval_h):
                    continue
            # one sweep at a time across branches: the heavy part runs in the background pool
            key = f"sweep:{branch}"
            self._sweep_jobs[key] = (sha, command, branch)
            if self.background.submit(key, lambda: self._sweep_worker(ref, branch, command),
                                      label=f"sweep {branch}"):
                return
            self._sweep_jobs.pop(key, None)

    def _sweep_worker(self, ref: str, branch: str, command: str) -> Any:
        """Background thread: check out the tip, run the tests, clean up. Never touches Board or Store."""
        ws = self.cfg.runs_dir / f"sweep-{branch.replace('/', '_')}"
        shutil.rmtree(ws, ignore_errors=True)
        try:
            gitops.prepare_workspace(self.cfg.repo, ws, ref, None)
            from koi import detect
            cpus = detect.verify_cpu_count(self.cfg.limits.verify_cpus)
            return sweep_mod.sweep(self.runner, ws, command, self.cfg.git.verify_timeout_min * 60,
                                   self.cfg.sweep.reruns, full=detect.parallel_verify(command, cpus), cpus=cpus)
        finally:
            shutil.rmtree(ws, ignore_errors=True)

    def _finish_sweep(self, fin: Any) -> None:
        """Engine thread: record a finished sweep job (also when paused state changed meanwhile)."""
        sha, command, branch = self._sweep_jobs.pop(fin.key, (None, None, fin.key.split(":", 1)[1]))
        if fin.error is not None:
            self.store.set(f"sweep_error_ts:{branch}", dt.datetime.now(dt.timezone.utc).isoformat())
            self.store.event("sweep_error", f"sweep failed: {fin.error}")
            routines.report(self, "test_sweep", False, f"{branch}: sweep failed: {str(fin.error)[:200]}")
            return
        res = fin.result
        if res.timed_out:  # says nothing about the tests: no failing result, no ticket
            self.store.set(f"sweep_error_ts:{branch}", dt.datetime.now(dt.timezone.utc).isoformat())
            self.store.event("sweep_error", f"{branch}: the tests timed out")
            routines.report(self, "test_sweep", False, f"{branch}: the tests timed out")
            return
        try:
            self.store.add_sweep(branch, sha, res.ok, res.failing, res.flaky, res.duration_s, command)
            self.store.event("sweep", f"{branch}@{sha[:8]}: {'ok' if res.ok else 'failing'}"
                                      f" ({len(res.failing)} failing, {len(res.flaky)} flaky)")
            routines.report(self, "test_sweep", True, f"{branch}: {'ok' if res.ok else 'failing'} "
                            f"({len(res.failing)} failing, {len(res.flaky)} flaky)", res.duration_s)
            self._sweep_tickets(branch, res)
        except Exception as e:  # recording must never stop the loop
            self.store.event("sweep_error", f"sweep failed: {e}")

    def suppressed(self, key: str) -> bool:
        """A dropped idea (store key `idea_suppressed:<key>`; the writer comes with the drop feature)."""
        return bool(self.store.get(f"idea_suppressed:{key}"))

    def file_idea(self, f: autoideas.Finding) -> Ticket | None:
        """`file_ideas` for one finding: its ticket, or None."""
        return self.file_ideas([f])[0]

    def file_ideas(self, findings: list[autoideas.Finding]) -> list[Ticket | None]:
        """File the findings of one pass; the skipped ones become at most one event (`idea_skips`). Never raises."""
        skipped: dict[str, str] = {}
        made = [self._file_one(f, skipped) for f in findings]
        try:
            idea_skips.record(self.store, skipped, [k for f, t in zip(findings, made) if t for k in f.all_keys()])
        except Exception as e:
            try:
                self.store.event("idea_error", f"could not record skipped ideas: {e}")
            except Exception:
                pass
        return made

    def _file_one(self, f: autoideas.Finding, skipped: dict[str, str]) -> Ticket | None:
        """File one `koi-autogenerated: ` ticket for a finding (pure code). No-op when off or duplicate; suppressed
        or over a cap it goes to `skipped` (key -> action). Never raises."""
        try:
            tickets = self.board.tickets()
            sup = any(self.suppressed(k) for k in f.all_keys())
            action, other = autoideas.decide(self.cfg, f, tickets, dt.date.today().isoformat(), sup)
            if action == "off":
                return None
            if action == "dedupe":
                self.board.update(other.id, log=f"koi saw this again ({f.source}): {f.key}")
                return None
            if action != "file":
                skipped[f.key] = action
                return None
            prio, reason = autoideas.priority(f)
            t = self.board.create(autoideas.title_of(f), autoideas.body_of(f, reason, other.id if other else None),
                                  kind=f.kind, priority=prio, requested_by="koi")
            self.store.event("idea_filed", f"{f.key}: priority {prio} ({reason})", t.id)
            return t
        except Exception:
            try:
                self.store.event("idea_error", f"could not file {f.key}: {traceback.format_exc(limit=2)}")
            except Exception:
                pass
            return None

    def _sweep_tickets(self, branch: str, res: Any) -> None:
        open_ = [t for t in self.board.tickets() if t.status != "done"]
        if res.failing:
            # ticket only the failing tests no open ticket already carries (partial overlap files the rest)
            carried = set().union(*(autoideas.idea_ids(t.body) for t in open_)) if open_ else set()
            fresh = [(i, sweep_mod.fingerprint(branch, i)) for i in res.failing]
            fresh = [(i, fp) for i, fp in fresh if fp not in carried]
            if fresh:
                detail = ("Failing tests:\n" + "\n".join(f"- `{i}`" for i, _ in fresh)
                          + f"\n\nOutput tail:\n```\n{res.output_tail[-1500:]}\n```")
                t = self.file_idea(autoideas.Finding(
                    source="sweep", key=fresh[0][1], keys=tuple(fp for _, fp in fresh),
                    title=f"Fix failing tests on {branch}",
                    why=f"The tests fail on `{branch}` (found by a test sweep, `{res.command}`).",
                    where=branch, kind="bug", severity="failing_test", detail=detail))
                if t:
                    self.notify(f"sweep: tests fail on {branch}; created {t.id}", t.id, kind="sweep",
                                short=push_text.tests_fail(branch, t.id))
        if res.flaky:
            existing = next((t for t in open_ if t.title in (autoideas.PREFIX + "Stabilize flaky tests",
                                                             "Stabilize flaky tests")), None)
            if existing:
                if not self.cfg.auto_ideas.enabled:
                    return  # auto_ideas off: file nothing, not even an extension of an open ticket
                new = [i for i in res.flaky if f"- `{i}`" not in existing.body]
                if new:
                    add = "".join(f"- `{i}`\n" for i in new)
                    head, sep, tail = existing.body.partition("\n## Log")
                    existing.body = head.rstrip("\n") + "\n" + add + (sep + tail if sep else "")
                    existing.path.write_text(existing.text())
                    self.board.update(existing.id, log=f"sweep on {branch}: new flaky tests: {', '.join(new)}")
            else:
                detail = "Flaky tests:\n" + "".join(f"- `{i}`\n" for i in res.flaky)
                t = self.file_idea(autoideas.Finding(
                    source="sweep", key="sweep:flaky", title="Stabilize flaky tests",
                    why="These tests failed and then passed on rerun (found by test sweeps). Make them deterministic.",
                    where=branch, kind="chore", severity="flaky", detail=detail))
                if t:
                    self.notify(f"sweep: flaky tests on {branch}; created {t.id}", t.id, kind="sweep",
                                short=push_text.tests_fail(branch, t.id, flaky=True))

    def run_idle_jobs(self) -> None:
        """Free housekeeping (koi.jobs) when nothing else is going on; never raises."""
        try:
            jobs.run_due(self, showing=self.showing)
        except Exception:
            self.notify(f"{self.cfg.name}: idle job error: {traceback.format_exc(limit=3)}", kind="error")

    def report_broken(self) -> None:
        """Tell the human once per broken ticket file (and again if it changes and is still broken)."""
        try:
            known = set(json.loads(self.store.get("broken_notified") or "[]"))
        except (json.JSONDecodeError, TypeError):
            known = set()
        current = {}
        for b in self.board.broken():
            try:
                mtime = b.path.stat().st_mtime_ns
            except OSError:
                mtime = 0
            current[f"{b.file}@{mtime}"] = b
        for key, b in current.items():
            if key not in known:
                self.notify(f"{b.describe()}. koi skips it until fixed: {b.hint}.", kind="broken")
        if set(current) != known:
            self.store.set("broken_notified", json.dumps(sorted(current)))
