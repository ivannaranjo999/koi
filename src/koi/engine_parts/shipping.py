"""Ship groups, ping-pong pairs, publish and commit identity of Engine."""

from __future__ import annotations

import json

from koi import coauthor, conflicts, finished_branches, gitcore, gitmerge, gitremote, pr_text, ticket_ids
from koi.board import CLOSED, Ticket
from koi.dropped import DROPPED


class ShippingMixin:
    # ------------------------------------------------------------ ping-pong
    def _pairs_state(self) -> dict:
        try:
            return json.loads(self.store.get("conflict_pairs") or "{}")
        except ValueError:
            return {}

    def _record_pair(self, tid: str, base_ids: list[str], files: list[str]) -> None:
        """A conflict of `tid` with the base-side tickets `base_ids` was resolved: count the pairs."""
        others = [b for b in base_ids if b != tid]
        if not others:
            return
        state = self._pairs_state()
        before = {(a, b) for a, b, _ in conflicts.pingpong(state)}
        for b in others:
            state = conflicts.record_pair(state, tid, b, files)
        self.store.set("conflict_pairs", json.dumps(state))
        for a, b, fl in conflicts.pingpong(state):
            if (a, b) not in before:
                self._decide("conflict", "pingpong", f"{a} and {b} conflicted twice on {', '.join(fl)}: they land "
                             "together or back-to-back, new work on those files waits", tid)

    def _pingpong_pairs(self) -> list[tuple[str, str, list[str]]]:
        """Flagged pairs; pairs with both members done or gone are cleared from the store."""
        state = self._pairs_state()
        if not state:
            return []
        open_ids = {t.id for t in self.board.tickets() if t.status not in CLOSED}
        kept = conflicts.prune_pairs(state, open_ids)
        if kept != state:
            self.store.set("conflict_pairs", json.dumps(kept) if kept else None)
        return conflicts.pingpong(kept)
    # ------------------------------------------------------------ ship groups
    def ship_group(self, t: Ticket) -> tuple[list[Ticket], list[str]]:
        """The tickets that merge together with `t`: `ships_with` in both directions, transitively.

        Returns (members including `t`, ordered by depends_on then number; partner ids not on the board)."""
        tickets = {x.id: x for x in self.board.tickets()}
        tickets.setdefault(t.id, t)
        seen, missing, todo = {t.id}, set(), [t.id]
        implicit: dict[str, set[str]] = {}
        for a, b, _ in self._pingpong_pairs():  # ping-pong pairs ship together once both are ready
            if all(i in tickets and tickets[i].status == "ready_to_merge" and tickets[i].meta.get("branch")
                   for i in (a, b)):
                implicit.setdefault(a, set()).add(b)
                implicit.setdefault(b, set()).add(a)
        while todo:
            cur = todo.pop()
            links = (set(tickets[cur].ships_with) | {x.id for x in tickets.values() if cur in x.ships_with and x.status != DROPPED}
                     | implicit.get(cur, set()))
            for pid in links - seen:
                seen.add(pid)
                if pid in tickets:
                    todo.append(pid)
                else:
                    missing.add(pid)
        left = sorted((tickets[i] for i in seen if i in tickets), key=lambda x: x.number)
        ordered: list[Ticket] = []
        while left:
            ids = {x.id for x in left}
            nxt = next((x for x in left if not ids & set(x.depends_on)), left[0])  # a cycle: by number
            ordered.append(nxt)
            left.remove(nxt)
        return ordered, sorted(missing, key=ticket_ids.sort_key)

    def ship_state(self, t: Ticket) -> tuple[list[Ticket], list[str]]:
        """(group members still to merge, partner ids to wait for). Partners already done count as shipped;
        a partner that is unknown, not ready_to_merge or has no branch is waited for. `t` itself is never
        in the waiting list (callers check its own branch)."""
        group, missing = self.ship_group(t)
        todo = [m for m in group if m.status != "done"]
        waiting = [m.id for m in todo if m.id != t.id and (
            m.status != "ready_to_merge" or not self._branch_ref(m))]
        return todo, waiting + missing
    # ---------------------------------------------------------------- remote
    def publish(self, t: Ticket) -> None:
        todo, waiting = self.ship_state(t)
        if waiting:
            self.notify(f"{t.id} “{t.title}” passed and waits for {', '.join(waiting)}: they ship together",
                        t.id, kind="waiting")
            return
        for m in todo if len(todo) > 1 else [t]:
            self._publish_one(m, [x.id for x in todo if x.id != m.id] if len(todo) > 1 else [])

    def _publish_one(self, t: Ticket, partners: list[str]) -> None:
        branch = t.meta.get("branch")
        g = self.cfg.git
        base = gitmerge.branch_base(g, self._hotfix_lane(t))
        link = pr_text.merge_yourself(branch, base) if branch else "it has no branch"
        if g.push and branch and gitremote.has_remote(self.cfg.repo, g.remote):
            try:
                gitremote.push(self.cfg.repo, g.remote, branch)
                finished_branches.note_pushed(self.store, branch)
                slug = gitremote.github_slug(self.cfg.repo, g.remote)
                token = self.cfg.secret("GITHUB_TOKEN")
                if t.meta.get("pr"):
                    link = str(t.meta["pr"])  # already open: the push updated it
                elif slug:
                    link = gitremote.compare_url(slug, base, branch)
                    if token and gitremote.opens_prs(self.cfg.repo, g):
                        link = self._open_pr(t, slug, token, base) or link
            except gitcore.GitError as e:
                self.notify(f"{t.id}: push failed: {e}", t.id, kind="error")
        together = f" (merge together with {', '.join(partners)}: they ship together)" if partners else ""
        self.notify(f"{t.id} “{t.title}” is ready to merge: {link}{together}", t.id, kind="ready_to_merge")

    def _open_pr(self, t: Ticket, slug: str, token: str, base: str) -> str | None:
        """The address of the new pull request; None when GitHub refused it (the branch is pushed all the same)."""
        try:
            link = gitremote.open_pr(slug, token, base, t.meta["branch"], pr_text.title(t),
                                     pr_text.for_ticket(self.cfg, self.store, t, self._base_ref(t)))
        except gitcore.GitError as e:
            self.notify(f"{t.id}: could not open the pull request: {e}", t.id, kind="error")
            return None
        self.board.update(t.id, pr=link, log=f"opened {link}")
        return link

    def _branch_gone(self, t: Ticket) -> None:
        """The pushed branch is no longer on the remote and the merge is not recognised: only a person knows whether the
        pull request was merged in another form or closed. Asks once; koi never pushes the branch again by itself."""
        why = pr_text.branch_gone(t, gitmerge.branch_base(self.cfg.git, self._hotfix_lane(t)))
        finished_branches.forget_pushed(self.store, t.meta["branch"])
        self.board.update(t.id, pr=None)  # a retry pushes the branch and opens a new one
        self._needs_human(self.board.get(t.id), why)

    def _hotfix_lane(self, t: Ticket) -> bool:
        """True when `t` takes the hotfix lane: `hotfix: true` and a separate work branch (with one branch there is
        nothing to bypass, so the ticket is a normal one)."""
        g = self.cfg.git
        return t.hotfix and g.work_branch != g.release_branch

    def _branch_ref(self, t: Ticket) -> str:
        """Where the ticket's branch is (`gitcore.branch_ref`), "" when it has none or it is gone everywhere."""
        branch = t.meta.get("branch")
        return gitcore.branch_ref(self.cfg.repo, branch, self.cfg.git.remote) if branch else ""

    def _base_ref(self, t: Ticket) -> str:
        """The ref a ticket's branch starts from and is measured against: the release branch for the hotfix lane."""
        g = self.cfg.git
        return gitcore.base_ref(self.cfg.repo, g.remote, gitmerge.branch_base(g, self._hotfix_lane(t)))

    def _identity(self, tickets, lead: str | None = None, release: bool = False) -> tuple[str | None, list[str]]:
        """(author "Name <email>" or None, `Co-authored-by` lines) for commits made for these tickets, per
        `git.commit_identity` (see `coauthor.commit_identity`). `lead` (the project human, for releases)
        authors instead of the first requester."""
        humans = list(tickets)
        g = self.cfg.git
        if lead and g.commit_identity == "human-author":
            humans.insert(0, lead)
        author, tr = coauthor.commit_identity(g.commit_identity, humans, self.cfg.repo, g.co_author)
        if release and not lead and author and g.commit_identity == "human-author":
            # no project human: koi stays the author of the release commit, requesters are co-authors
            tr.insert(1, f"Co-authored-by: {author}")
            author = None
        return author, tr

    def _agent_env(self, ticket_id: str, role: str, author: str | None) -> dict[str, str]:
        """Git identity env for an agent container: koi commits, but the human is the author in human-author mode."""
        parsed = coauthor.parse(author) if author else None
        name, email = parsed if parsed else ("koi", coauthor.KOI_EMAIL)
        return {"GIT_AUTHOR_NAME": name, "GIT_COMMITTER_NAME": "koi",
                "GIT_AUTHOR_EMAIL": email, "GIT_COMMITTER_EMAIL": coauthor.KOI_EMAIL,
                "KOI_TICKET": ticket_id, "KOI_ROLE": role}
