"""Proof gate of Engine (T-416): a coding ticket reaches review only with proof or a stated reason (no AI)."""

from __future__ import annotations

from pathlib import Path

from koi import paths, proof
from koi.board import Ticket

FAIL_REASON = ("no proof: run the change like a user and save the output in out/proof/, "
               "or give no_proof in result.json")
EXCERPT_LINES = 30
EXCERPT_CHARS = 4000


class ProofGate:
    def _proofs(self, tid: str) -> Path:
        return paths.proofs_dir(self.cfg.name) / tid

    def _collect_proof(self, t: Ticket, role: str, run_id: int, out_dir: Path, result: dict) -> None:
        """Keep what a successful coding run left in out/. Never raises: a failure counts as no proof."""
        if self.cfg.proof.mode == "off":
            return
        try:
            meta = self.board.get(t.id).meta
            reason = proof.no_proof_reason(result, meta)
            if reason:  # kept until the gate passes, so a later role of the same round does not erase it
                self.board.update(t.id, no_proof_reason=reason)
            dest = self._proofs(t.id)
            got = proof.collect(out_dir, dest, run_id, role, result.get("show_first"))
            if got.skipped:
                self.store.event("proof_skipped", f"{role} run {run_id}: " + "; ".join(got.skipped)[:1000], t.id)
            if got.files:
                total = sum(len(r["files"]) for r in proof.index(dest))
                self.board.update(t.id, proof_new=int(meta.get("proof_new") or 0) + len(got.files), proof=total)
        except Exception as e:  # noqa: BLE001
            self.store.event("proof_error", f"could not collect proof of {role} run {run_id}: {e}", t.id)

    def _proof_gate(self, t: Ticket, role: str) -> bool:
        """True when the coding round may go on to review."""
        mode = self.cfg.proof.mode
        if mode == "off":
            return True
        meta = self.board.get(t.id).meta
        new = int(meta.get("proof_new") or 0)
        reason = str(meta.get("no_proof_reason") or "") or proof.no_proof_reason({}, meta)
        if new:
            self._decide("proof", "attached", f"{new} proof file(s) from this coding round", t.id, {"files": new})
            self._proof_note(t.id, self._attached_note(t.id, new))
        elif reason:
            self._decide("proof", "none", reason, t.id)
            self.board.update(t.id, log=f"{role}: no proof: {reason}")
        elif mode == "warn":
            self._decide("proof", "missing", "no proof attached (proof.mode: warn)", t.id)
            self._proof_note(t.id, "## No proof attached\nThe coding run left nothing in out/proof/ or out/shots/ "
                                   "and gave no `no_proof` reason. Check the change yourself.\n")
        else:
            self._decide("proof", "missing", "no proof and no reason: not sent to review", t.id)
            self._proof_note(t.id, self._instruction_note())
            self._fail(t, role, FAIL_REASON)
            return False
        if new or meta.get("no_proof_reason"):
            self.board.update(t.id, proof_new=0, no_proof_reason="")
        return True

    def _proof_note(self, tid: str, text: str) -> None:
        self.board.add_handoff(tid, "coordinator", f"# {tid} · coordinator\n{text}")

    def _instruction_note(self) -> str:
        p = self.cfg.proof
        lines = ["## Proof is missing: the ticket did not go to review",
                 "Run what you changed like a user and save the output in out/proof/ (screenshots in out/shots/ "
                 'count), or set "no_proof": "<why nothing can be run>" in result.json.']
        if p.run_command:
            lines.append(f"How to run the product: `{p.run_command}`")
        if p.url:
            lines.append(f"Page to check: {p.url} (koi-shot)")
        return "\n".join(lines) + "\n"

    def _attached_note(self, tid: str, new: int) -> str:
        """The newest `new` files of the ticket's proof, with the start of the first text one."""
        dest = self._proofs(tid)
        lines, excerpt = [f"## Proof attached ({new} file(s); copies in ctx/proof/)"], ""
        try:
            runs = proof.index(dest)
            files = [f for r in runs for f in r["files"]][:new]
            if runs and runs[0]["left_out"]:
                lines.append(f"koi kept {runs[0]['left_out']} of the latest run.")
            lines += [f"- {f.get('name')} ({f.get('kind')}, {f.get('bytes')} bytes)" for f in files]
            text = next((f for f in files if f.get("kind") == "text"), None)
            if text:
                excerpt = proof.excerpt(dest, text["stored"], EXCERPT_LINES - 1)[:EXCERPT_CHARS]
                # indented, so the agent-written text cannot close a code fence or pose as a heading
                lines += ["", f"Start of {text.get('name')}:", ""] + [f"    {x}" for x in excerpt.splitlines()]
        except Exception as e:  # noqa: BLE001
            self.store.event("proof_error", f"could not describe proof: {e}", tid)
        return "\n".join(lines) + "\n"
