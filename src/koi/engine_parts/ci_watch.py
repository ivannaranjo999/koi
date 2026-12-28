"""CiWatchMixin: the routine `ci_results`: do the tests on the git host keep failing? (T-591)

It reads the results of the commits koi pushed on a worker thread of its own, so no merge, release or loop turn waits
for the host. What the results mean: `koi.ci_results`; the host itself: `koi.ci_host`.
"""

from __future__ import annotations

import datetime as dt

from koi import autoideas, ci, ci_host, ci_results, push_text, routines
from koi.background import BackgroundPool
from koi.ci_results import iso

ERROR_WAIT = dt.timedelta(hours=1)
LIMIT_WAIT = (dt.timedelta(minutes=10), dt.timedelta(hours=6))  # least and most, whatever the host says


class CiWatchMixin:
    _ci_pool: BackgroundPool | None = None

    def note_ci_push(self, line: str, sha: str, refs: list[str], verified: bool) -> None:
        """koi pushed a commit whose result is read later. Never raises: a push must not fail for it."""
        try:
            ci_results.note_push(self.store, line, sha, refs, verified)
        except Exception as e:  # noqa: BLE001
            self.store.event("ci_results_error", f"could not note the push of {sha[:8]}: {type(e).__name__}")

    def _note_published(self, rec: dict) -> None:
        """The same for a published release or hotfix: its commit is on the release branch and often the work branch."""
        if not rec.get("remote"):
            return
        g, verified = self.cfg.git, bool(self.cfg.commands.verify)
        for branch in rec["branches"]:
            if branch == g.release_branch:
                self.note_ci_push("release", rec["commit"], [branch, rec["tag"]], verified)
            if branch == g.work_branch:
                self.note_ci_push("work", rec["commit"], [branch], verified)

    def ci_watch_tick(self) -> None:
        """Every tick: take over what the worker read, or start it when a result is due. Never raises."""
        try:
            self._ci_step(ci_results.utcnow())
        except Exception as e:  # noqa: BLE001
            text = f"failed: {type(e).__name__}: {e}"
            state = ci_results.load(self.store)
            state["next"] = iso(ci_results.utcnow() + ERROR_WAIT)
            ci_results.save(self.store, state)
            self.store.event(ci_results.NAME, text)
            routines.report(self, ci_results.NAME, False, text)

    def _ci_step(self, now: dt.datetime) -> None:
        self._ci_pool = pool = self._ci_pool or BackgroundPool(1)
        for fin in pool.poll():
            if fin.error is not None:
                raise fin.error
            self._ci_finish(fin.result, now)
        if pool.is_running(ci_results.NAME):
            return
        state = ci_results.load(self.store)
        if ci_results.take_pushes(self.store, state):
            state = ci_results.load(self.store)
        asked = self.store.get(ci_results.ASKED_KEY) == "1"
        if not asked and (not ci_results.busy(state) or iso(now) < state["next"]):
            return
        if asked:
            self.store.set(ci_results.ASKED_KEY, None)
        workflows = ci.test_workflows(self.cfg.repo)
        host = ci_host.host_for(self.cfg.repo, self.cfg.git.remote, self.cfg.secret("GITHUB_TOKEN")) if workflows else None
        if host is None:  # nothing to watch (any more)
            ci_results.save(self.store, {})
            routines.report(self, ci_results.NAME, True, "no tests on a git host koi can read")
            return
        commits = ci_results.to_check(state, asked)
        if not commits:
            routines.report(self, ci_results.NAME, True, "nothing to check: koi has not pushed yet")
            return
        state["next"], state["host"] = iso(now + ci_results.CHECK_EVERY), host.name
        ci_results.save(self.store, state)
        pool.submit(ci_results.NAME, lambda: ci_results.read(host, commits, workflows, now), label="test results")

    def _ci_finish(self, got: dict, now: dt.datetime) -> None:
        g = self.cfg.git
        state = ci_results.load(self.store)
        before = state["series"]
        ci_results.apply(state, got["updates"], {"work": g.work_branch, "release": g.release_branch})
        waiting = any(c["state"] == "waiting" for c in state["commits"])
        wait, state["problem"] = (ci_results.CHECK_EVERY if waiting else ci_results.OPEN_EVERY), None
        if (e := got["error"]) is not None:
            wait = ci_results.CHECK_EVERY
            if e.kind == "access":
                wait = ERROR_WAIT
            elif e.kind == "limit":
                wait = min(max(e.retry_at - now, LIMIT_WAIT[0]), LIMIT_WAIT[1])
            state["problem"] = {"kind": e.kind, "text": str(e), "wait": e.kind != "other",
                                "key": bool(self.cfg.secret("GITHUB_TOKEN"))}
        else:
            state["checked"] = iso(now)
        state["next"] = iso(now + wait)
        ci_results.save(self.store, state)  # before anything is told or filed: a restart must not repeat it
        result = ci_results.last_results(state) or "no result yet"
        routines.report(self, ci_results.NAME, True, f"{state['problem']['text']}; {result}" if state["problem"] else result)
        if before and not state["series"]:
            self.store.event(ci_results.NAME, f"the tests on {state['host']} no longer fail")
        if state["series"]:
            self._ci_series(state)

    def _ci_series(self, state: dict) -> None:
        """An open series: one bug and one message, each once."""
        series = state["series"]
        if not series.get("ticket") and not series.get("dismissed"):
            key = series["key"]
            mine = next((t for t in self.board.tickets() if key in autoideas.idea_ids(t.body)), None)  # filed before a crash
            made = mine or self.file_idea(ci_results.finding(state, self.cfg.commands.verify))
            if made is not None:
                series["ticket"] = made.id
                ci_results.save(self.store, state)
        if not series.get("told"):
            series["told"] = True
            ci_results.save(self.store, state)
            text = ci_results.sentence(state)
            self.store.event(ci_results.NAME, text)
            self.notify(f"{self.cfg.name}: {text}. {ci_results.link(state)}".rstrip(), series.get("ticket"),
                        kind="human_action",
                        short=push_text.host_tests_fail(state["host"], ci_results.places(state), ci_results.link(state)))
