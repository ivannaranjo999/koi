"""Puts away the branch of a dropped ticket: a tag `dropped/T-x` keeps the work, then the branch goes."""

from __future__ import annotations

from koi import dropped, gitclean, gitcore, gitops, gitremote


class DropsMixin:
    def settle_dropped(self) -> None:
        """Every tick, once nothing works on the ticket any more. The status is all it needs, so a hand edit of the
        ticket file works too. Its run and scratch folders go with the normal cleanup."""
        todo = [t for t in self.board.tickets() if t.status == dropped.DROPPED and t.meta.get("branch")]
        if not todo:
            return
        busy = self.busy_tickets()
        g, repo = self.cfg.git, self.cfg.repo
        for t in todo:
            if t.id in busy:
                continue
            branch = str(t.meta["branch"])
            remote = g.remote if g.push and gitremote.has_remote(repo, g.remote) else None
            try:
                tag = gitclean.retire_branch(repo, branch, t.id, remote)
            except (gitcore.GitError, OSError) as e:  # the branch stays; said once, tried again every tick
                if self.store.get(f"drop_error:{t.id}") != str(e):
                    self.store.set(f"drop_error:{t.id}", str(e))
                    self.store.event("error", f"could not put away {branch}: {e}", t.id)
                continue
            left = " (the branch is checked out, so it stays)" if gitops.ref_exists(repo, f"refs/heads/{branch}") else ""
            self.board.update(t.id, branch=None, **{dropped.TAG: tag},
                              log=f"branch {branch} is now the tag {tag}{left}" if tag else f"branch {branch} was gone already")
