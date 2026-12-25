"""Release of Engine: unreleased tickets, tag and publish, self-update."""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import uuid
from pathlib import Path

from koi import coauthor, gitops, push_text, runner_health
from koi.board import BrokenTicketError, Ticket
from koi.engine_parts.common import _now

MAX_COMMIT_LINES = 200  # notes of a project without a changelog: they go into a tag message
KOI_SUBJECT = re.compile(r"^T-\d+: | [(]merged by koi[)]$")


class ReleaseMixin:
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
        Returns the version. Raises release_mod.ReleaseError or gitops.GitError.
        """
        from koi import release as release_mod

        g = self.cfg.git
        lock = release_mod.ReleaseLock(self.cfg.release_lock_path, by, (g.verify_timeout_min + 30) * 60)
        with lock:  # not held over the notify and the self-update (that may exec koi with this pid)
            if lock.stale_reason:
                self.store.event("release_lock_stale", lock.stale_reason)
            new_version, tag, included = self._release_locked(version)
        work, rel = g.work_branch, g.release_branch
        ids = [t.id for t in self.unreleased_tickets() if t.id in included]
        for i in ids:
            self._mirror_notify(i, "released")
        self.store.set("unreleased_tickets", json.dumps([i for i in self._unreleased_ids() if i not in included]))
        self.store.set("release_failed_at", None)
        self.store.set("release_failed_msg", None)
        self.store.set("release_blocked_since", None)
        where = f"{work} merged into {rel}" if work != rel else f"tagged on {rel}"
        self.notify(f"{self.cfg.name} released {tag} ({where})"
                    + (f": {', '.join(ids)}" if ids else ""), kind="release",
                    short=push_text.released(tag, len(ids)))
        if g.self_update and work != rel:  # koi itself: the release branch is what koi runs
            self._self_update_after_release(tag)
        self.schedule_health_scan()
        return new_version

    def schedule_health_scan(self, delay_s: int = 300) -> None:
        """Run the health scan (doctor checks, incl. runtime parity) `delay_s` from now instead of at the hourly time."""
        import datetime as dt
        from koi import autoideas
        try:
            t = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=autoideas.SCAN_INTERVAL_S - delay_s)
            self.store.set("health_scan_t", t.isoformat())
        except Exception:  # noqa: BLE001
            pass

    def _release_locked(self, version: str | None) -> tuple[str, str, list[str]]:
        """The release itself, in a workspace of its own; the caller holds the release lock."""
        from koi import release as release_mod

        g, repo = self.cfg.git, self.cfg.repo
        work, rel = g.work_branch, g.release_branch
        remote = g.remote if gitops.has_remote(repo, g.remote) else None
        for old in [self.cfg.runs_dir / "release", *self.cfg.runs_dir.glob("release-*")]:
            shutil.rmtree(old, ignore_errors=True)  # leftovers: only the lock holder releases
        ws = self.cfg.runs_dir / f"release-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        included = self._unreleased_ids()
        try:
            if remote:
                gitops.fetch_remote(repo, remote)
            gitops.ensure_work_branch(repo, remote, work, rel)
            work_ref = gitops.base_ref(repo, g.remote, work)
            author, tr = self._identity([self._ticket_or_none(i) for i in included],
                                        lead=coauthor.project_human(repo, g.co_author), release=True)
            gitops.prepare_workspace(repo, ws, work_ref, None, tr, author)
            rel_sha = gitops.git("rev-parse", "HEAD", cwd=ws)
            if work != rel:
                rel_ref = gitops.base_ref(repo, g.remote, rel)
                if not gitops.ref_exists(repo, rel_ref):
                    raise release_mod.ReleaseError(f"release branch {rel} does not exist")
                gitops.git("fetch", "-q", str(repo), f"+{rel_ref}:refs/koi/release", cwd=ws)
                rel_sha = gitops.git("rev-parse", "refs/koi/release", cwd=ws)
                if gitops.unreleased_commits(ws, "refs/koi/release", "HEAD"):  # hotfix on the release branch
                    label = gitops.last_tag(repo, rel_sha) or rel_sha[:7]
                    ok, info = gitops.merge_into_workspace(ws, "refs/koi/release",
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
            text = changelog.read_text() if has_changelog else ""
            tag_text = (gitops.git("show", f"refs/tags/{last}:CHANGELOG.md", cwd=repo, check=False)
                        if last and has_changelog else "")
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
                changelog.write_text(rolled)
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
                if not gitops.is_ancestor(ws, rel_sha, "HEAD"):
                    raise release_mod.ReleaseError(f"release branch {rel} is not an ancestor of {work}")
                gitops.git("checkout", "-q", "--detach", "refs/koi/release", cwd=ws)
                message = f"Release {tag}\n\n{notes}" if notes else f"Release {tag}"
                ok, info = gitops.merge_into_workspace(ws, work_tip, message)
                if not ok:
                    raise release_mod.ReleaseError(f"could not merge {work} into {rel} for the release: {info}")
            if g.verify_command:
                # same CPUs and xdist as a merge verify (the whole suite, not related-first): serial on an
                # agent's CPUs this took ~9 min on koi itself
                cmd, cpus = self._verify_plan(ws, related=False)
                code, output = self.runner.run_command(ws, cmd, g.verify_timeout_min * 60, cpus=cpus)
                problem = runner_health.infra_result(code, output) if code != 0 and self.cfg.runner.kind == "docker" else None
                if problem is not None:
                    self._runner_infra(problem, None)
                    raise release_mod.ReleaseError(f"Docker cannot start containers: {problem.reason}")
                if code != 0:
                    raise release_mod.ReleaseError(f"`{g.verify_command}` failed on the release (exit {code}); "
                                                   f"nothing was published.\n{output[-1500:]}")
            gitops.git("tag", "-a", tag, "-m", f"Release {tag}\n\n{notes}" if notes else f"Release {tag}", cwd=ws)
            sha = gitops.git("rev-parse", "HEAD", cwd=ws)
            self._publish_release(ws, sha, tag, remote, [work] if work == rel else [rel, work])
        finally:
            shutil.rmtree(ws, ignore_errors=True)
        return new_version, tag, included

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
                        f"(or has local changes), so koi did not restart; update it by hand.", kind="release_failed",
                        short=push_text.not_restarted(tag, rel))

    def _publish_release(self, ws: Path, sha: str, tag: str, remote: str | None, branches: list[str]) -> None:
        """Bring the release commit and tag into the host repo and move the branches; one atomic push."""
        repo = self.cfg.repo
        ref = f"refs/koi/publish/{tag}"  # per tag: never shared with another publish
        gitops.git("fetch", "-q", str(ws), f"+{sha}:{ref}", f"refs/tags/{tag}:refs/tags/{tag}", cwd=repo)
        try:
            if remote:
                # plain push (no +, no lease): the remote refuses anything but a fast-forward; all or nothing
                gitops.git("push", "-q", "--atomic", remote,
                           *[f"{ref}:refs/heads/{b}" for b in branches], f"refs/tags/{tag}", cwd=repo)
                gitops.fetch_remote(repo, remote)
                for b in branches:
                    gitops.fast_forward_checkout(repo, remote, b)
            else:
                for b in branches:
                    gitops.advance_local_branch(repo, b, ref)
        except gitops.GitError:
            gitops.git("tag", "-d", tag, cwd=repo, check=False)
            raise
        finally:
            gitops.git("update-ref", "-d", ref, cwd=repo, check=False)
