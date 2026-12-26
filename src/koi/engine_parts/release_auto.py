"""Automatic release of Engine: idle detection, model decision, max-wait."""

from __future__ import annotations

import datetime as dt
import json
import shutil
from typing import Any, Callable

from koi import gitops, limit_reasons, push_text, routines
from koi.board import CLOSED
from koi.engine_parts.common import _now


class AutoReleaseMixin:
    _release_job: dict | None = None  # the release whose tests run in the background; its lock is held (memory only)

    def _release_idle(self, everything: list) -> tuple[bool, bool]:
        """(idle, blocked_long): no ticket in an open status; only tickets that wait for you
        (needs_human or an approval gate) left and the newest is old."""
        open_status = {"backlog", "planned", "in_progress", "review", "testing", "merging"} - set(self.approve_stages)
        if any(t.status in open_status for t in everything):
            return False, False
        hours = self.cfg.git.release_idle_blocked_hours
        waits = {"needs_human", *self.approve_stages}
        stuck = [t for t in everything if t.status in waits]
        if not stuck:
            return True, False
        if not hours:
            return False, False
        newest = None
        for t in stuck:
            raw = t.meta.get("updated")
            try:
                when = raw if isinstance(raw, dt.datetime) else dt.datetime.fromisoformat(str(raw))
            except ValueError:
                continue
            newest = when if newest is None or when > newest else newest
        if newest is None:
            return False, False
        return False, dt.datetime.now(newest.tzinfo) - newest >= dt.timedelta(hours=hours)

    def _only_waits_for_tokens(self) -> bool:
        """There are open tickets and the scheduler held each one this tick only for usage or budget: not for a person,
        another ticket or a slot. A ticket without a recorded reason (it runs, merges or starts next) counts as work."""
        open_ids = {t.id for t in self.board.tickets() if t.status not in (*CLOSED, "split")}
        held: dict[str, set[str]] = {}
        for r in self.reasons.all():
            for tid in r.tickets:
                held.setdefault(tid, set()).add(r.code)
        return bool(open_ids) and all(held.get(i) and held[i] <= limit_reasons.WAITS_FOR_TOKENS for i in open_ids)

    def _release_inputs(self) -> tuple[list, list[str], dict[str, list[str]], int, str, bool, bool]:
        """(tickets, unreleased changelog lines, open children by parent, commits, work-branch sha, idle,
        blocked_long)."""
        from koi import release as release_mod

        g, repo = self.cfg.git, self.cfg.repo
        pending = self.unreleased_tickets()
        try:
            g_since = (f"refs/heads/{g.release_branch}" if g.work_branch != g.release_branch
                       else (f"refs/tags/{self._last_tag()}" if self._last_tag() else None))
            have = {t.id for t in pending}
            for tid in gitops.merged_ticket_ids(repo, f"refs/heads/{g.work_branch}", g_since):
                t = self._ticket_or_none(tid)
                if t and t.status == "done" and tid not in have:
                    pending.append(t)
                    have.add(tid)
        except gitops.GitError:
            pass
        everything = self.board.tickets()
        by_id = {t.id: t for t in everything}
        open_children: dict[str, list[str]] = {}
        for t in everything:
            parent = t.meta.get("parent")
            if parent and t.status not in CLOSED:
                open_children.setdefault(str(parent), []).append(t.id)
        tickets = []
        for t in pending:
            pend = [p for p in t.ships_with if p in by_id and by_id[p].status not in CLOSED]
            parent = t.meta.get("parent")
            tickets.append(release_mod.ReleaseTicket(t.id, t.title, str(parent) if parent else None, t.touches, pend, t.kind))
        ref = f"refs/heads/{g.work_branch}"
        sha = gitops.git("rev-parse", "--verify", "-q", ref, cwd=repo, check=False)
        lines: list[str] = []
        commits = 0
        if sha:
            text = gitops.git("show", f"{ref}:CHANGELOG.md", cwd=repo, check=False)
            since = (f"refs/heads/{g.release_branch}" if g.work_branch != g.release_branch
                     else (f"refs/tags/{self._last_tag()}" if self._last_tag() else None))
            if since and gitops.ref_exists(repo, since):
                commits = len(gitops.unreleased_commits(repo, ref, since))
            if gitops.git("ls-tree", "--name-only", ref, "--", "CHANGELOG.md", cwd=repo, check=False):
                lines = release_mod.unreleased_lines(text)
            elif pending or commits:  # no changelog: the lines the release itself would generate
                known = since if since and gitops.ref_exists(repo, since) else None
                lines = self._generated_lines([t.id for t in pending], repo, ref, known)
        idle, blocked_long = self._release_idle(everything)
        return tickets, lines, open_children, commits, sha, idle, blocked_long

    def _last_tag(self) -> str | None:
        try:
            return gitops.last_tag(self.cfg.repo)
        except Exception:
            return None

    def _ask_release_model(self, tickets: list, lines: list[str], prompt: str) -> tuple[bool, str]:
        """Ask the small model (injectable: `self.release_model_fn(prompt, model) -> text`). Any failure: no."""
        from koi import release as release_mod

        try:
            fn = self.release_model_fn or release_mod.ask_model
            answer = release_mod.parse_answer(fn(prompt, self.cfg.models.model("small")))
        except Exception as e:  # timeouts, missing CLI, bad JSON: never release on an error
            return False, f"model call failed ({type(e).__name__}); waiting"
        if answer is None:
            return False, "model answer not understood; waiting"
        return answer

    def _decide_release(self) -> tuple[Any, bool]:
        """(decision, changed): the rules (and the model when unsure); `changed` = the inputs differ from last time."""
        import hashlib

        from koi import release as release_mod

        g = self.cfg.git
        tickets, lines, open_children, commits, sha, idle, blocked_long = self._release_inputs()
        settled, only_tokens = self._release_settled(), self._only_waits_for_tokens()
        key = hashlib.sha1(json.dumps([[t.id, t.ships_pending, t.parent, t.kind] for t in tickets], default=str).encode()
                           + json.dumps([lines, open_children, commits, sha, g.release, g.release_every,
                                         g.release_ask_model, idle, blocked_long, settled, only_tokens], sort_keys=True).encode()).hexdigest()
        last = self._last_release_decision()
        if key == self.store.get("release_decision_key") and last and "waits_for" in last:  # without: stored by an older koi
            d = release_mod.Decision(last["action"], last["reason"], bool(last.get("blocked")),
                                     tuple(last["waits_for"]))
            return self._apply_max_wait(d), False
        d = release_mod.decide(tickets, lines, release_mod.ReleaseRules(g.release_every), open_children, commits,
                               idle, blocked_long, settled, g.release_debounce_minutes, only_tokens)
        data: dict[str, Any] = {"tickets": [f"{t.id} {t.title}" for t in tickets], "lines": lines[:40],
                                "open_children": open_children, "commits": commits}
        if d.action == "unsure":
            if not lines:
                d = release_mod.Decision("wait", "no unreleased changelog lines to judge (not asking the model)", True)
            elif g.release == "auto" and g.release_ask_model:
                prompt = release_mod.release_prompt(data["tickets"], lines)
                data["prompt"] = prompt
                yes, why = self._ask_release_model(tickets, lines, prompt)
                d = release_mod.Decision("release" if yes else "wait", f"small model: {'yes' if yes else 'no'}, {why}",
                                         not yes)
            else:
                d = release_mod.Decision("wait", d.reason + " (not asking the model)", True)
        self.store.set("release_decision_key", key)
        self.store.set("release_last_decision", json.dumps({"at": _now(), "action": d.action, "reason": d.reason,
                                                            "blocked": d.blocked, "waits_for": list(d.waits_for)}))
        self.store.event("release_check", f"{d.action}: {d.reason}")
        self._decide("release", d.action, d.reason, data=data)
        return self._apply_max_wait(d), True

    def _release_settled(self) -> bool:
        """The last merge is at least `git.release_debounce_minutes` old (no timestamp or 0 minutes: settled)."""
        minutes = self.cfg.git.release_debounce_minutes
        at = self.store.get("release_last_merge_at")
        if not minutes or not at:
            return True
        try:
            then = dt.datetime.fromisoformat(at)
        except ValueError:
            return True
        return dt.datetime.now(dt.timezone.utc) - then >= dt.timedelta(minutes=minutes)

    def _apply_max_wait(self, d: Any) -> Any:
        """Track since when finished work waits without a clear signal (`release_blocked_since`: docs-only or
        unsure); after `git.release_max_wait_days` turn the wait into a release. Never applies to a ships_with
        wait. Cleared when not blocked (and after a release)."""
        from koi import release as release_mod

        if not d.blocked:
            if self.store.get("release_blocked_since"):
                self.store.set("release_blocked_since", None)
            return d
        since = self.store.get("release_blocked_since")
        if not since:
            since = _now()
            self.store.set("release_blocked_since", since)
        days = self.cfg.git.release_max_wait_days
        try:
            waited = dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(since)
        except ValueError:
            return d
        if days and waited >= dt.timedelta(days=days):
            self.store.event("release_check", f"release: blocked since {since} (max wait {days:g} days)")
            return release_mod.Decision("release", f"{d.reason}; blocked since {since}, over the {days:g} day max wait: "
                                        "releasing the finished work")
        return d

    def _last_release_decision(self) -> dict | None:
        try:
            d = json.loads(self.store.get("release_last_decision") or "null")
        except json.JSONDecodeError:
            return None
        return d if isinstance(d, dict) and "action" in d and "reason" in d else None

    def auto_release(self) -> None:
        """Decide after the work branch or the set of merged tickets changed whether to release (see
        `release.decide`); `git.release: manual` records the decision but never acts. Releasing uses a scratch
        checkout, so it may happen while agents run. A failure is retried after `remote_sync_minutes` and notified
        once per distinct error."""
        g = self.cfg.git
        if self._release_job:
            return  # `_release_tested` goes on when its tests end
        if not self.settle_release():
            return  # a tag here may not be published, so nothing that reads tags can decide
        if (ids := self._merges_in_flight()):
            routines.report(self, "auto_release", True, f"waiting: merge in flight ({', '.join(ids)})")
            return
        try:
            d, changed = self._decide_release()
        except (gitops.GitError, OSError) as e:
            self.store.event("release_check_error", str(e)[:300])
            routines.report(self, "auto_release", False, f"release check failed: {e}")
            return
        if g.release != "auto" or d.action != "release":
            routines.report(self, "auto_release", True, f"{d.action}: {d.reason}")
            return
        failed = self.store.get("release_failed_at")
        now = dt.datetime.now(dt.timezone.utc)
        if failed and now - dt.datetime.fromisoformat(failed) < dt.timedelta(minutes=self.cfg.limits.remote_sync_minutes):
            return  # waiting to retry: keep the last (failing) report
        self._auto_released(lambda: self._start_release("auto", d.reason), d.reason)

    def _auto_released(self, step: Callable[[], str | None], reason: str) -> None:
        """Do one step of an automatic release and record how it went."""
        from koi.release import ReleaseBusy, ReleaseError

        try:
            version = step()
            if version is None:
                routines.report(self, "auto_release", True, f"testing {self._release_job['tag']}")
                return
            self._decide("release", "released", f"released v{version}: {reason}", None, {"version": version})
            routines.report(self, "auto_release", True, f"released v{version}")
        except ReleaseBusy as e:  # another release (manual, button) is running: wait, do not fail
            routines.report(self, "auto_release", True, f"waiting: {e}")
        except (ReleaseError, gitops.GitError) as e:
            msg = str(e)
            routines.report(self, "auto_release", False, msg,
                            kind="code" if isinstance(e, ReleaseError) else None)  # a refused release is not an outage
            same = msg == self.store.get("release_failed_msg")
            if not same:  # log once per state change, not on every retry
                self._decide("release", "failed", msg, None, {"retry_minutes": self.cfg.limits.remote_sync_minutes})
            self.store.set("release_failed_at", _now())
            if not same:
                self.store.set("release_failed_msg", msg)
                quiet = msg.startswith("nothing to release")
                self.notify(f"{self.cfg.name}: automatic release did not happen: {msg}", kind="release_failed",
                            push=not quiet, short=push_text.release_failed(msg))

    # ------------------------------------------------------------ the tests of a release run beside the loop
    def _start_release(self, by: str, reason: str = "", version: str | None = None) -> str | None:
        """Release without making the loop wait: its tests run on the background pool, `_release_tested` goes on.
        Returns the version when it is out already (no tests to run), else None. No merge starts meanwhile
        (`_merge_slot_free`), so what was tested is what gets published. Raises like `release`."""
        lock = self._release_lock(by)
        lock.acquire()
        try:
            job = self._open_release(lock, version)
            if isinstance(job, str):
                return job
            if not self.cfg.git.verify_command:
                return self._close_release(job, job["test"])
            self._release_job = {**job, "lock": lock, "by": by, "reason": reason}
            self.background.submit("release", job["test"], label="release tests")
            return None
        finally:
            if self._release_job is None:
                lock.release()

    def _release_tested(self, fin) -> None:
        """The tests of the release ended (engine thread)."""
        from koi.release import ReleaseError

        job, self._release_job = self._release_job, None
        if job is None:
            return

        def result() -> tuple[int, str]:
            if fin.error is not None:
                raise ReleaseError(f"the tests of the release could not run: {fin.error}")
            return fin.result

        try:
            if job["by"] == "auto":
                self._auto_released(lambda: self._close_release(job, result), job["reason"])
            elif (text := self._release_said(lambda: self._close_release(job, result))).startswith("release failed"):
                self.notify(f"{self.cfg.name}: {text}", kind="release_failed", short=push_text.release_failed(text))
        finally:
            job["lock"].release()
            self._retry_held()  # merges waited for it

    def _drop_release(self) -> None:
        """koi stops: forget a release under test (its command is stopped); nothing of it was published."""
        if (job := self._release_job) is not None:
            self._release_job = None
            shutil.rmtree(job["ws"], ignore_errors=True)
            job["lock"].release()

    def _release_said(self, step: Callable[[], str | None]) -> str:
        from koi.release import ReleaseBusy, ReleaseError

        try:
            version = step()
        except ReleaseBusy as e:
            return f"release not started: {e}"
        except (ReleaseError, gitops.GitError) as e:
            self.store.event("release_failed", str(e)[:500])
            return f"release failed: {e}"
        return f"released v{version}" if version else f"testing {self._release_job['tag']}; you get a message when it is out"

    def release_text(self, version: str | None = None, by: str = "manual", wait: bool = True) -> str:
        """For `koi release` and Telegram `/release` (`wait=False`: it runs in the loop): release and say what
        happened, never raises."""
        return self._release_said(lambda: self.release(version, by=by) if wait else self._start_release(by, version=version))
