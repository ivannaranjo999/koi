"""Hotfix lane merge of Engine: merge into the release branch, tag, merge back."""

from __future__ import annotations

import datetime as dt
import shutil
from pathlib import Path

from koi import gitcore, gitmerge, gitops, gitworkspace, human_actions, old_failures, prompts, release_recover, textfile
from koi.board import Ticket
from koi.engine_parts.common import BUILD_ROLES


class HotfixMixin:
    # --------------------------------------------------------- hotfix lane
    def _merge_hotfix(self, t: Ticket, ws: Path, remote: str | None) -> bool:
        """Hotfix lane: merge the ticket into the release branch, verify, tag the next patch release, publish, then
        merge the release branch back into the work branch. Never forces; nothing is published unless every
        step before it worked. A merge-back conflict leaves the release done and asks a human (`human_actions`)."""
        from koi import release as release_mod

        if not self.settle_release(now=True):  # its tag may be in the way
            self._unpark_merge(t.id)  # the next `sync_remote` tries again
            return False
        if self.board.get(t.id).status != t.status:
            return True  # it was this hotfix: published before koi died, and finished now
        g, repo = self.cfg.git, self.cfg.repo
        rel, work = g.release_branch, g.work_branch
        rel_ref = gitcore.base_ref(repo, g.remote, rel)
        if not gitops.ref_exists(repo, rel_ref):
            self._needs_human(t, f"hotfix: release branch {rel} does not exist")
            return False
        author, tr = self._identity([t])
        ok, res = gitmerge.merge_in_workspace(repo, ws, rel_ref, self._branch_ref(t) or t.meta["branch"],
                                              f"{t.id}: {t.title} (merged by koi)", tr, author)
        if not ok:
            self.board.add_handoff(t.id, "coordinator", (
                f"# {t.id} · coordinator\n## Merge conflict\nThis hotfix no longer merges into {rel}. "
                f"Conflicting files:\n{res}\n\n## Next step\nRebase onto origin/{rel} (not {work}), resolve the "
                f"conflicts keeping both sides' intent, run {prompts.RELATED_TESTS} and commit.\n"))
            self._conflict_event(t.id, "builder", str(res).split(), "hotfix")
            self._conflict(self.board.get(t.id), f"hotfix conflicts with {rel}")
            return False
        last = gitops.last_tag(repo, rel_ref)
        changelog = ws / "CHANGELOG.md"
        has_changelog = changelog.is_file()  # optional: never created here
        text = textfile.read(changelog) if has_changelog else ""
        if has_changelog and "## Unreleased" not in text:
            text = text.rstrip("\n") + "\n\n## Unreleased\n"
        if not release_mod.unreleased_lines(text):  # the ticket's own changelog line, else one from its title
            text = text.replace("## Unreleased\n", f"## Unreleased\n\n- {t.title} ({t.id})\n", 1)
        version = release_mod.next_patch(last)[1:] if last else release_mod.next_version(text, None)
        tag = f"v{version}"
        if gitops.ref_exists(repo, f"refs/tags/{tag}"):
            self.notify(f"{t.id}: hotfix release tag {tag} already exists; will retry", t.id, kind="error")
            return False
        if has_changelog:
            textfile.write_like(changelog, release_mod.roll_changelog(text, version, dt.date.today().isoformat()))
        release_mod.bump_files(ws, version)
        gitops.git("add", "-A", cwd=ws)
        if gitops.git("status", "--porcelain", cwd=ws):  # else tag the merge commit itself
            gitops.git("commit", "-q", "-m", f"Release {tag}", cwd=ws)
        if self.cfg.commands.verify:
            base = gitops.git("rev-parse", rel_ref, cwd=repo)
            self._submit_verify("hotfix", t, ws, remote, rel=rel, tag=tag, version=version, base=base)
            return False  # tests run in the background; `_complete_hotfix` finishes the release
        return self._complete_hotfix(t, ws, remote, rel, tag, version, 0, "")

    def _complete_hotfix(self, t: Ticket, ws: Path, remote: str | None, rel: str, tag: str, version: str,
                         code: int, output: str, verdict: old_failures.Verdict | None = None) -> bool:
        """The hotfix commit in ws is verified: bounce on a red run, else tag, publish and merge back. `verdict`: only
        when the release branch fails too (baseline.py)."""
        from koi import release as release_mod

        changelog = ws / "CHANGELOG.md"
        if code != 0 and self._infra_command(code, output, t.id):
            self.store.event("runner_gate", "hotfix tests could not start (Docker); the hotfix waits", t.id)
            return False
        if code == 124:
            self._merge_timed_out(t)
            return False
        if code != 0 and not (verdict and verdict.only_old):
            self._judge(t.id, "reviewer", 0)
            self._judge(t.id, BUILD_ROLES, 0)
            self.board.add_handoff(t.id, "coordinator", (
                f"# {t.id} · coordinator\n## Checks failed after merging with the latest {rel}\n"
                f"Command: `{self.cfg.commands.verify}` (exit {code})\n"
                f"{old_failures.work(verdict, rel) if verdict else ''}\n```\n{output[-3000:]}\n```\n\n"
                f"## Next step\nRebase onto origin/{rel} and fix the {'new ' if verdict else ''}failures.\n"))
            self._bounce(self.board.get(t.id), old_failures.rejected(verdict, self.cfg.commands.verify) if verdict
                         else f"`{self.cfg.commands.verify}` failed on the merged hotfix")
            return False
        notes = (release_mod.section_text(textfile.read(changelog), version) if changelog.is_file()
                 else f"- {t.title} ({t.id})")
        gitops.git("tag", "-a", tag, "-m", f"Release {tag}\n\n{notes}" if notes else f"Release {tag}", cwd=ws)
        sha = gitops.git("rev-parse", "HEAD", cwd=ws)
        try:
            with self._release_lock(f"hotfix {t.id}"):
                self._settle_publishing()
                rec = self._publish_release(ws, sha, tag, remote, [rel], hotfix=t.id,
                                            still=old_failures.landed(verdict, rel) if verdict else "")
                self._save_failures(sha, verdict.after if verdict else old_failures.GREEN, rel)
                self._finish_hotfix(rec)
        except release_mod.ReleaseBusy as e:
            self.store.event("merge", f"the hotfix waits: {e}", t.id)
            self._unpark_merge(t.id)
            return False
        return True

    def _finish_hotfix(self, rec: dict) -> None:
        """The bookkeeping of a published hotfix, also of one that was cut off; the caller holds the release lock."""
        t = self._ticket_or_none(rec["hotfix"])
        if t is not None:
            if t.meta.get("released") != rec["tag"]:
                self._hotfix_published(t, rec["commit"], rec["tag"], rec["branches"][0], rec["remote"], rec.get("still", ""))
            self._merge_back(t, rec["tag"], rec["remote"])
        release_recover.clear(self.store, self.cfg.repo, rec)

    def _hotfix_published(self, t: Ticket, sha: str, tag: str, rel: str, remote: str | None,
                          still: str = "") -> None:
        g, repo, branch = self.cfg.git, self.cfg.repo, t.meta["branch"]
        self._judge_merged(t.id)
        if not int(self.board.get(t.id).meta.get("conflicts") or 0):
            self.store.event("merge", "kind=none", t.id)
        self.board.update(t.id, status="done", merged=sha[:12], released=tag,
                          log=f"hotfix merged into {rel} and released as {tag} ({sha[:12]})" + (f"; {still}" if still else ""))
        if (why := self._blocking_why(t.id)):
            self._needs_human(self.board.get(t.id), why, return_to="done")
        self.notify(f"{t.id} “{t.title}” hotfix released as {tag} on {rel} ✔" + (f" ({still})" if still else ""), t.id,
                    kind="release")
        self.apply_brain(self.board.get(t.id))
        if g.delete_merged_branch:
            gitops.delete_branch(repo, branch, remote)

    def _merge_back(self, t: Ticket, tag: str, remote: str | None) -> None:
        """Merge the hotfix release into the work branch so dev has the fix. A conflict is never left half-merged:
        the ticket gets an open human action naming the files."""
        g, repo = self.cfg.git, self.cfg.repo
        rel, work = g.release_branch, g.work_branch
        ws = self.cfg.runs_dir / f"merge-back-{t.id}"
        shutil.rmtree(ws, ignore_errors=True)
        try:
            author, tr = self._identity([t])
            gitworkspace.prepare_workspace(repo, ws, gitcore.base_ref(repo, g.remote, work), None, tr, author)
            gitops.git("fetch", "-q", str(repo), f"+refs/tags/{tag}:refs/tags/{tag}", cwd=ws)
            ok, info = gitmerge.merge_into_workspace(ws, f"refs/tags/{tag}^{{commit}}", f"Merge {rel} ({tag}) into {work}")
            if ok:
                gitmerge.publish_merge(repo, ws, info, remote, work)
                if remote:
                    self.note_ci_push("work", info, [work], False)
                    gitmerge.fast_forward_checkout(repo, remote, work)
                self.store.event("merge_back", f"{rel} ({tag}) merged into {work}", t.id)
                return
            why = f"merging {rel} ({tag}) into {work} conflicts: {info}"
        except gitcore.GitError as e:
            why = f"merging {rel} ({tag}) into {work} failed: {e}"
        finally:
            shutil.rmtree(ws, ignore_errors=True)
        self.store.event("merge_back_conflict", why, t.id)
        action = {"what": f"Merge {rel} into {work} by hand ({tag} is released, {work} lacks it)",
                  "why": why, "how": f"git checkout {work} && git merge {rel}; resolve the conflicts, commit, push",
                  "blocking": False, "role": "coordinator", "status": "open"}
        try:
            allv, _added, _merged = human_actions.merge(self.board.get(t.id), [action])
            self.board.update(t.id, human_actions=allv, log=f"hotfix merge-back needs you: {why}")
        except Exception as e:  # noqa: BLE001 - the notification below still reaches the owner
            self.store.event("human_action_error", f"could not record merge-back action: {e}", t.id)
        self.notify(f"{t.id}: hotfix {tag} is released, but {why}. Merge {rel} into {work} by hand.", t.id,
                    kind="human_action")
