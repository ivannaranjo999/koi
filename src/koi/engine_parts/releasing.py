"""Release of Engine: unreleased tickets, tag and publish, self-update."""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Callable

from koi import (
    coauthor, fixed_values, gitops, old_failures, release_recover, routines, runner_health, releases_log, gitcore, gitremote,
    gitmerge, gitworkspace, project_kind, textfile,
)
from koi.board import BrokenTicketError, Ticket
from koi.engine_parts.common import _now

MAX_COMMIT_LINES = 200  # notes of a project without a changelog: they go into a tag message
KOI_SUBJECT = re.compile(r"^T-\d+: | [(]merged by koi[)]$")


class ReleaseMixin:
    _settle_failed_at: dt.datetime | None = None  # when a leftover release could not be settled
    _settle_error = ""  # logged once per distinct error

    # --------------------------------------------------------------- release
    def _note_unreleased(self, tid: str) -> None:
        ids = self._unreleased_ids()
        if tid not in ids:
            self.store.set("unreleased_tickets", json.dumps(ids + [tid]))
        self.store.set("release_last_merge_at", _now())

    def _ticket_or_none(self, tid: str):
        try:
            return self.board.get(tid)
        except (KeyError, BrokenTicketError):
            return None

    def _unreleased_ids(self) -> list[str]:
        try:
            ids = json.loads(self.store.get("unreleased_tickets") or "[]")
        except json.JSONDecodeError:
            return []
        return [str(i) for i in ids] if isinstance(ids, list) else []

    def unreleased_tickets(self) -> list[Ticket]:
        """Done tickets merged since the last release, in merge order."""
        out = []
        for tid in self._unreleased_ids():
            try:
                t = self.board.get(tid)
            except (KeyError, BrokenTicketError):
                continue  # a broken file is reported by the board scan, not here
            if t.status == "done":
                out.append(t)
        return out

    def _generated_lines(self, ids: list[str], repo: Path, work: str, since: str | None) -> list[str]:
        """Changelog lines koi writes itself: the merged tickets' titles; with `since` or `work` commits but no
        ticket, the commit subjects (merge commits left out)."""
        tickets = [t for t in (self._ticket_or_none(i) for i in ids) if t]
        if tickets:
            return [f"- {t.title} ({t.id})" for t in tickets]
        rng = f"{since}..{work}" if since else work
        subjects = gitops.git("log", "--no-merges", "--format=%s", rng, cwd=repo, check=False).splitlines()
        lines = ["- " + KOI_SUBJECT.sub("", s) for s in subjects if s.strip()]
        if len(lines) > MAX_COMMIT_LINES:
            lines = lines[:MAX_COMMIT_LINES] + [f"- … and {len(lines) - MAX_COMMIT_LINES} earlier commits"]
        return lines

    def release(self, version: str | None = None, by: str = "manual") -> str:
        """Release the work branch: merge back release-branch hotfixes, bump versions, roll the changelog
        (a project without CHANGELOG.md gets the notes from the ticket titles and keeps having none),
        with a work branch: one `--no-ff` merge commit `Release vX.Y.Z` on the release branch, verify, tag, push both branches. Never forces.

        Everything happens in a fresh workspace; nothing is published unless every step succeeded.
                Only one release runs per project (a lock file); a second caller gets release_mod.ReleaseBusy.
        Returns the version. Raises release_mod.ReleaseError or gitcore.GitError. Waits for the tests; in the loop use
        `_start_release` (release_auto.py).
        """
        with self._release_lock(by) as lock:  # held until the bookkeeping is done: a record without a lock is a leftover
            job = self._open_release(lock, version)
            return job if isinstance(job, str) else self._close_release(job, job["test"])

    def _open_release(self, lock, version: str | None) -> dict | str:
        """Everything before the tests; the caller holds `lock`. Returns the job for `_close_release`, or the version of
        a cut-off release that this call finished when nothing came after it."""
        from koi import release as release_mod

        if lock.stale_reason:
            self.store.event("release_lock_stale", lock.stale_reason)
        finished = self._settle_publishing()
        try:
            return self._prepare_release(version)
        except release_mod.ReleaseError as e:
            if finished and not version and str(e).startswith("nothing to release"):
                return finished
            raise

    def _close_release(self, job: dict, result: Callable[[], tuple[int, str]]) -> str:
        """Tag and publish the job when `result()` (exit code and output of its tests) is good. Returns the version."""
        try:
            rec = self._publish_tested(job, *result())
        finally:
            shutil.rmtree(job["ws"], ignore_errors=True)
        self._finish_release(rec)
        return rec["tag"][1:]

    def _release_lock(self, by: str):
        from koi.release import ReleaseLock

        runs = 2 if project_kind.small(self.cfg) else 1  # the release branch may be tested too (baseline.py)
        return ReleaseLock(self.cfg.release_lock_path, by, (runs * self.cfg.git.verify_timeout_min + 30) * 60)

    def _finish_release(self, rec: dict) -> None:
        """The bookkeeping of a published release; the caller holds the release lock. After a crash it runs again, but
        tells about the release only once."""
        g, tag, included, ids = self.cfg.git, rec["tag"], rec.get("included") or [], rec.get("tickets") or []
        rel, work = rec["branches"][0], rec["branches"][-1]
        self.store.set("unreleased_tickets", json.dumps([i for i in self._unreleased_ids() if i not in included]))
        self.store.set("release_failed_at", None)
        self.store.set("release_failed_msg", None)
        self.store.set("release_blocked_since", None)
        if not rec.get("told"):
            rec["told"] = True
            release_recover.save(self.store, rec)
            where = f"{work} merged into {rel}" if work != rel else f"tagged on {rel}"
            self.notify(f"{self.cfg.name} released {tag} ({where})"
                        + (f": {', '.join(ids)}" if ids else "")
                        + (f" ({rec['still']})" if rec.get("still") else ""), kind="release")
        release_recover.clear(self.store, self.cfg.repo, rec)  # before the restart, so that it cannot repeat
        if g.self_update and work != rel:  # koi itself: the release branch is what koi runs
            self._self_update_after_release(tag)
        self.schedule_health_scan()

    # ------------------------------------------------------------ a release that was cut off
    def settle_release(self, now: bool = False) -> bool:
        """Settle what a release left that died while publishing (see `release_recover`). True: every tag here can be
        trusted. False: a release is running, or git cannot tell yet; asked again after `fixed_values.REMOTE_SYNC_MINUTES`
        (`now`: at once)."""
        from koi.release import ReleaseBusy

        if release_recover.load(self.store) is None:
            return True
        clock = dt.datetime.now(dt.timezone.utc)
        wait = dt.timedelta(minutes=fixed_values.REMOTE_SYNC_MINUTES)
        if not now and self._settle_failed_at and clock - self._settle_failed_at < wait:
            return False
        try:
            with self._release_lock("recovery"):
                self._settle_publishing()
        except ReleaseBusy:
            return False
        except gitcore.GitError as e:
            self._settle_failed_at = clock
            routines.report(self, "auto_release", False, str(e))
            if str(e) != self._settle_error:
                self._settle_error = str(e)
                self.store.event("release_unsettled", str(e)[:500])
            return False
        self._settle_failed_at, self._settle_error = None, ""
        return True

    def _settle_publishing(self) -> str | None:
        """The caller holds the release lock, so a record here is a leftover. Published: finish it, and return the
        version (None for a hotfix). Not published: take its tag away, the next release makes it again.
        GitError when git cannot tell; nothing is changed then."""
        rec = release_recover.load(self.store)
        if rec is None:
            return None
        repo, tag = self.cfg.repo, rec["tag"]
        try:
            out = release_recover.published(repo, rec)
            if not out:
                release_recover.withdraw(repo, rec)
        except gitcore.GitError as e:
            raise gitcore.GitError(f"release {tag} was cut off and koi cannot tell yet whether it was published; "
                                  f"releases and their deploys wait: {e}") from e
        if not out:
            release_recover.clear(self.store, repo, rec)
            self.store.event("release_recovered", f"{tag} was cut off before it was published: taken back")
            return None
        self.store.event("release_recovered", f"{tag} was cut off after it was published: finishing it")
        self._complete_publish(rec)
        if rec.get("hotfix"):
            self._finish_hotfix(rec)
            return None
        self._finish_release(rec)
        return tag[1:]

    def _complete_publish(self, rec: dict) -> None:
        releases_log.note(self.store, rec["tag"], rec["at"])
        self._note_published(rec)
        if (problem := release_recover.complete(self.cfg.repo, rec)):
            self.notify(f"{self.cfg.name}: {rec['tag']} is released, but a branch here did not follow: {problem}",
                        kind="error")

    def schedule_health_scan(self, delay_s: int = 300) -> None:
        """Run the health scan (doctor checks, incl. runtime parity) `delay_s` from now instead of at the hourly time."""
        import datetime as dt
        from koi import autoideas
        try:
            t = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=autoideas.SCAN_INTERVAL_S - delay_s)
            self.store.set("health_scan_t", t.isoformat())
        except Exception:  # noqa: BLE001
            pass

    def _prepare_release(self, version: str | None) -> dict:
        """Build the release commit in a workspace of its own; the caller holds the release lock. `test` in the returned
        job runs the tests: it uses no board or store, so it may run on another thread."""
        from koi import release as release_mod

        g, repo = self.cfg.git, self.cfg.repo
        work, rel = g.work_branch, g.release_branch
        remote = g.remote if gitremote.has_remote(repo, g.remote) else None
        for old in [self.cfg.runs_dir / "release", *self.cfg.runs_dir.glob("release-*")]:
            shutil.rmtree(old, ignore_errors=True)  # leftovers: only the lock holder releases
        ws = self.cfg.runs_dir / f"release-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        included = self._unreleased_ids()
        try:
            if remote:
                gitremote.fetch_remote(repo, remote)
            gitworkspace.ensure_work_branch(repo, remote, work, rel)
            work_ref = gitcore.base_ref(repo, g.remote, work)
            author, tr = self._identity([self._ticket_or_none(i) for i in included],
                                        lead=coauthor.project_human(repo, g.co_author), release=True)
            gitworkspace.prepare_workspace(repo, ws, work_ref, None, tr, author)
            rel_sha = gitops.git("rev-parse", "HEAD", cwd=ws)
            if work != rel:
                rel_ref = gitcore.base_ref(repo, g.remote, rel)
                if not gitops.ref_exists(repo, rel_ref):
                    raise release_mod.ReleaseError(f"release branch {rel} does not exist")
                gitops.git("fetch", "-q", str(repo), f"+{rel_ref}:refs/koi/release", cwd=ws)
                rel_sha = gitops.git("rev-parse", "refs/koi/release", cwd=ws)
                if gitops.unreleased_commits(ws, "refs/koi/release", "HEAD"):  # hotfix on the release branch
                    label = gitops.last_tag(repo, rel_sha) or rel_sha[:7]
                    ok, info = gitmerge.merge_into_workspace(ws, "refs/koi/release",
                                                           f"Merge {rel} ({label}) into {work}")
                    if not ok:
                        raise release_mod.ReleaseError(
                            f"{rel} has commits {work} lacks and they conflict with {work}; merge {rel} into "
                            f"{work} by hand, then release again. Conflicting files:\n{info}")
            last = gitops.last_tag(repo)
            since = "refs/koi/release" if work != rel else (f"refs/tags/{last}" if last else None)
            if since and not gitops.unreleased_commits(ws, "HEAD", since):
                raise release_mod.ReleaseError(f"nothing to release: {work} has no commits since the last release")
            changelog = ws / "CHANGELOG.md"
            has_changelog = changelog.is_file()  # optional: without one the text only lives in memory
            text = textfile.read(changelog) if has_changelog else ""
            tagged = gitcore.file_at(repo, f"refs/tags/{last}", "CHANGELOG.md") if last and has_changelog else None
            tag_text = textfile.decode(tagged or b"")
            text, moved = release_mod.repair_changelog(text, tag_text)
            for tid in gitops.merged_ticket_ids(ws, "HEAD", since):  # merged per git, missing from the list
                t = self._ticket_or_none(tid)
                if t and t.status == "done" and tid not in included:
                    included.append(tid)
            generated: list[str] = []
            if not release_mod.unreleased_lines(text):  # merged without a changelog line: use the titles
                if has_changelog:
                    generated = [f"- {t.title} ({t.id})" for t in map(self._ticket_or_none, included) if t]
                else:
                    generated = self._generated_lines(included, ws, "HEAD", since)
                    if not generated:
                        raise release_mod.ReleaseError(
                            f"nothing to release: {work} has no commits since the last release")
                if generated:
                    text = release_mod.add_unreleased(text, generated)
            if has_changelog and (moved or generated):
                self.store.event("changelog_repair", f"moved {len(moved)} line(s) to Unreleased, generated {len(generated)}")
            new_version = release_mod.next_version(text, last, version)
            tag = f"v{new_version}"
            if gitops.ref_exists(repo, f"refs/tags/{tag}") or (
                    remote and gitops.git("ls-remote", "--tags", remote, f"refs/tags/{tag}", cwd=repo)):
                raise release_mod.ReleaseError(f"tag {tag} already exists")
            rolled = release_mod.roll_changelog(text, new_version, dt.date.today().isoformat())
            if has_changelog:
                textfile.write_like(changelog, rolled)
            release_mod.bump_files(ws, new_version)
            gitops.git("add", "-A", cwd=ws)
            split = work != rel
            if gitops.git("status", "--porcelain", cwd=ws):  # no changelog and no version file: tag the tip
                gitops.git("commit", "-q", "-m", f"Release prep {tag}" if split else f"Release {tag}", cwd=ws)
            work_tip = gitops.git("rev-parse", "HEAD", cwd=ws)
            notes = release_mod.section_text(rolled, new_version)
            partial = self._partial_release_lines(included)
            if partial:
                notes = (notes + "\n\n" if notes else "") + "Partly finished ideas:\n\n" + "\n".join(partial)
            if split:  # ONE merge commit on the release branch: first-parent history = list of releases
                if not gitcore.is_ancestor(ws, rel_sha, "HEAD"):
                    raise release_mod.ReleaseError(f"release branch {rel} is not an ancestor of {work}")
                gitops.git("checkout", "-q", "--detach", "refs/koi/release", cwd=ws)
                message = f"Release {tag}\n\n{notes}" if notes else f"Release {tag}"
                ok, info = gitmerge.merge_into_workspace(ws, work_tip, message)
                if not ok:
                    raise release_mod.ReleaseError(f"could not merge {work} into {rel} for the release: {info}")
            job = {"ws": ws, "tag": tag, "notes": notes, "included": included, "remote": remote,
                   "branches": [rel, work] if split else [work], "command": self.cfg.commands.verify, "test": lambda: (0, ""),
                   "base": rel_sha, "old": self._old_failures(rel_sha, rel)}
            if self.cfg.commands.verify:
                job["test"] = self._release_test(job)
            return job
        except BaseException:
            shutil.rmtree(ws, ignore_errors=True)
            raise

    def _publish_tested(self, job: dict, code: int, output: str, base_run: tuple[int, str] | None = None) -> dict:
        """The tests of a prepared release ended: refuse it, or tag and publish it. Returns its record."""
        from koi import release as release_mod

        ws, tag, notes = job["ws"], job["tag"], job["notes"]
        for ran, said in [(code, output), *([base_run] if base_run else [])]:
            problem = runner_health.infra_result(ran, said) if ran != 0 and self.cfg.runner.kind == "docker" else None
            if problem is not None:
                self._runner_infra(problem, None)
                raise release_mod.ReleaseError(f"Docker cannot start containers: {problem.reason}")
        verdict = self._release_verdict(job, code, output, base_run)
        if verdict and verdict.new:
            raise release_mod.ReleaseError(f"{old_failures.rejected(verdict, job['command'])}; nothing was published")
        if code != 0 and not verdict:
            raise release_mod.ReleaseError(f"`{job['command']}` failed on the release (exit {code}); "
                                           f"nothing was published.\n{output[-1500:]}")
        gitops.git("tag", "-a", tag, "-m", f"Release {tag}\n\n{notes}" if notes else f"Release {tag}", cwd=ws)
        sha = gitops.git("rev-parse", "HEAD", cwd=ws)
        ids = [t.id for t in self.unreleased_tickets() if t.id in job["included"]]
        rec = self._publish_release(ws, sha, tag, job["remote"], job["branches"], included=job["included"], tickets=ids,
                                    still=old_failures.landed(verdict, job["branches"][0]) if verdict else "")
        known = verdict.after if verdict else old_failures.GREEN
        for branch in job["branches"]:  # all of them are at the release now
            self._save_failures(sha, known, branch)
        return rec

    def _partial_release_lines(self, included: list[str]) -> list[str]:
        """`part N of M of T-x` lines for released tickets whose parent idea still has open children."""
        from koi import release as release_mod

        try:
            everything = self.board.tickets()
        except Exception:  # noqa: BLE001 - release notes are optional
            return []
        counts: dict[str, list[int]] = {}
        parents: dict[str, str | None] = {}
        for t in everything:
            parent = t.meta.get("parent")
            parent = str(parent) if parent else None
            parents[t.id] = parent
            if parent and t.status != "dropped":
                c = counts.setdefault(parent, [0, 0])
                c[1] += 1
                c[0] += t.status == "done"
        pairs = [(i, parents.get(i)) for i in included]
        return release_mod.partial_notes(pairs, {k: (v[0], v[1]) for k, v in counts.items()})

    def self_update_ready(self, tag: str) -> bool:
        """True when koi's checkout is on the release branch and exactly at `tag` (no notify)."""
        repo, rel = self.cfg.repo, self.cfg.git.release_branch
        head = gitops.git("rev-parse", "HEAD", cwd=repo, check=False)
        tagged = gitops.git("rev-list", "-n1", f"refs/tags/{tag}", cwd=repo, check=False)
        return bool(gitops.current_branch(repo) == rel and head and head == tagged)

    def _self_update_after_release(self, tag: str) -> None:
        """koi's own checkout follows the release branch: if it is on it (and now at the release), restart."""
        if self.self_update_ready(tag):
            self.self_updated = True
        else:
            rel = self.cfg.git.release_branch
            self.notify(f"{self.cfg.name}: released {tag}, but koi's checkout is not on {rel} at the release "
                        f"(or has local changes), so koi did not restart; update it by hand.", kind="release_failed")

    def _publish_release(self, ws: Path, sha: str, tag: str, remote: str | None, branches: list[str],
                         **about) -> dict:
        """Bring the release commit and tag into the host repo and publish them: one atomic push, or without a remote
        the move of the release branch (`branches[0]`). The caller holds the release lock, has settled a leftover
        record, and clears the returned one after its bookkeeping (`about` = what that needs after a crash)."""
        repo, ref = self.cfg.repo, release_recover.publish_ref(tag)
        rec = {"tag": tag, "commit": sha, "object": gitops.git("rev-parse", f"refs/tags/{tag}", cwd=ws),
               "remote": remote, "branches": branches, "at": _now(), **about}
        release_recover.save(self.store, rec)  # before the tag exists here
        try:
            gitops.git("fetch", "-q", str(ws), f"+{sha}:{ref}", f"refs/tags/{tag}:refs/tags/{tag}", cwd=repo)
            if remote:
                # plain push (no +, no lease): the remote refuses anything but a fast-forward; all or nothing
                gitops.git("push", "-q", "--atomic", remote,
                           *[f"{ref}:refs/heads/{b}" for b in branches], f"refs/tags/{tag}", cwd=repo)
            else:
                gitmerge.advance_local_branch(repo, branches[0], ref)
        except gitcore.GitError:
            if release_recover.take_back(self.store, repo, rec):
                raise
        self._complete_publish(rec)
        return rec
