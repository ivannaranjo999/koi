"""Damage gate of Engine (T-390): measures each coding run's diff; one that deletes or rewrites unrelated code
goes back to the coding role before review, unless the run says why (no AI)."""

from __future__ import annotations

from koi import damage
from koi.board import Ticket
from koi.config import CodeConfig


class DamageGate:
    def _damage_gate(self, t: Ticket, role: str, run_id: int, base: str, branch: str, result: dict) -> bool:
        """True when the ticket may go on. An error while measuring is only logged: it never holds a ticket."""
        try:
            meta = self.board.get(t.id).meta
            plan = meta["plan_touches"] or [] if "plan_touches" in meta else t.touches
            own = t.touches if "plan_touches" in meta and not plan else None  # only the builder's own list exists
            accepted = {str(x) for x in meta.get("removal_ok") or []}
            limit = int(self.cfg.code.max_unrelated_lines)
            d = damage.measure(self.cfg.repo, base, f"refs/heads/{branch}", list(plan), own)
            found = d.unrelated(limit or CodeConfig.max_unrelated_lines, accepted)
            why = damage.reason(result)
            back = bool(found and not why and limit > 0)
            self.store.add_damage(run_id, t.id, d, bool(found and not why), back, why)
        except Exception as e:  # noqa: BLE001
            self.store.event("damage_error", f"could not measure the damage of {role} run {run_id}: {e}", t.id)
            return True
        if not found:
            return True
        names = ", ".join(f.path for f in found[:3]) + (", ..." if len(found) > 3 else "")
        data = {"files": [f.path for f in found[:20]], "removed": sum(f.removed for f in found)}
        if back:
            self.board.add_handoff(t.id, "coordinator", damage.note(t.id, found))
            self._decide("damage", "sent back", f"deletes or rewrites unrelated code: {names}", t.id, data)
            self._fail(t, role, f"unrelated code deleted or rewritten: {names}")
            return False
        if why:  # accepted for these files, so the next run or role needs no reason again; the reviewer reads it
            self.board.update(t.id, removal_ok=sorted(accepted | {f.path for f in found}))
            listed = "\n".join(f"- {f.path}" for f in found[:20])
            self.board.add_handoff(t.id, "coordinator", (
                f"# {t.id} · coordinator\n## Code removed outside the plan\nThe {role} gave this reason: {why}\n{listed}\n"
                "Check that the ticket really needs it.\n"))
        self._decide("damage", "kept" if why else "noted", why or f"removes code outside the plan: {names}", t.id, data)
        return True
