"""Stage outcomes of Engine: what happens after the planner, coder, reviewer, tester and custom stages."""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path
from typing import Any
from koi import transcript
from koi import codesize, gitops, investigation
from koi.board import Ticket, normalize_kind, parse as parse_ticket
from koi.config import TIERS
from koi.workflow import END, Stage
from koi.engine_parts.common import CODING_ROLES, MAX_CONTINUATIONS, RISKS, _brain_areas, _child_priority, _coding_complexity, _coding_roles


class OutcomesMixin:
    # ------------------------------------------------------------ transitions
    def _after_planner(self, t: Ticket, result: dict, workdir: Path) -> None:
        out = workdir / "out"
        if (out / "project-summary.md").exists():
            shutil.copy(out / "project-summary.md", self.board.summary_path)
        found = investigation.read(out)
        if found:
            self.board.set_body(t.id, investigation.with_section(self.board.get(t.id).body, found),
                                log="planner: investigation recorded")
        new_files = sorted((out / "tickets").glob("*.md"))
        if not new_files and investigation.normalize_resolution(result.get("resolution")) == "not_a_bug":
            why = str(result.get("summary") or "").strip() or "no explanation given"
            self.board.update(t.id, status="done", resolution="not_a_bug", attempts=0,
                              log="planner: closed as not a bug")
            self._decide("investigate", "not_a_bug", why, t.id)
            self.notify(f"{t.id} “{t.title}” was closed as not a bug: {why}", t.id, kind="planned", push=False)
            return
        if new_files:
            created = self._import_tickets(t, new_files)
            self.board.update(t.id, status="split", attempts=0,
                              log=f"planner: split into {', '.join(created)}")
            reasons = [str(self.board.get(c).meta.get("split_reason") or "") for c in created]
            reasons = list(dict.fromkeys(r for r in reasons if r))  # children usually share one reason
            why = " / ".join(reasons) if reasons else "no reason given"
            self._decide("split", "split", why, t.id, {"children": created})
            self.notify(f"{t.id} “{t.title}” was split into {', '.join(created)}", t.id, kind="planned", push=False)
            return
        next_role = result.get("next_role") if result.get("next_role") in CODING_ROLES else "programmer"
        role = t.role if t.role in CODING_ROLES else next_role
        chain = _coding_roles(result.get("build_roles"))
        then_roles: list[str] = []
        if chain:
            role, then_roles = chain[0], chain[1:]
        complexity = result.get("complexity") if result.get("complexity") in TIERS else t.meta.get("complexity")
        complexity = _coding_complexity(role, complexity)
        status = self._after_plan_status(t)
        extra: dict[str, Any] = {}
        if result.get("risk") in RISKS:
            extra["risk"] = result["risk"]
        touches = result.get("touches")
        if isinstance(touches, list) and any(str(x).strip() for x in touches):
            extra["touches"] = [str(x).strip() for x in touches if str(x).strip()]
        areas = _brain_areas(result.get("brain_areas"))
        if areas:
            extra["brain_areas"] = areas
        kind = normalize_kind(result.get("kind"))
        if kind and self.board.get(t.id).kind != "bug":  # a human's `bug` is never downgraded
            extra["kind"] = kind
        if result.get("hotfix") is True and not self.board.get(t.id).meta.get("branch"):
            extra["hotfix"] = True  # a branch already cut from the work branch cannot switch lanes
        self._decide("split", "single", str(t.meta.get("split_reason") or "") or "single ticket", t.id)
        then_note = f" then {', '.join(then_roles)}" if then_roles else ""
        self.board.update(t.id, status=status, role=role, then_roles=then_roles, attempts=0, bounces=0, docs_bounces=0, conflicts=0,
                          complexity=complexity, **extra,
                          log=f"planner: plan ready for {role}{then_note} ({complexity or 'unrated'})")

    def _after_plan_status(self, t: Ticket) -> str:
        """Where a planned ticket goes: the planner stage's on_pass; a ticket with a branch skips the pick-up stage."""
        wf = self.cfg.workflow
        target = self._stage(t, "planner").on_pass
        nxt = wf.get(target)
        if t.meta.get("branch") and nxt is not None and nxt.kind == "automatic" and not nxt.roles and nxt.id != END:
            target = nxt.on_pass
        return target

    def _import_tickets(self, parent: Ticket, files: list[Path]) -> list[str]:
        mapping: dict[str, str] = {}
        pending: list[tuple[str, dict, str]] = []
        for f in files:
            meta, body = parse_ticket(f.read_text())
            key = f.stem.split("-", 1)[0]
            pending.append((key, meta, body))
        for key, meta, body in pending:
            role = meta.get("role") if meta.get("role") in CODING_ROLES else "programmer"
            complexity = meta.get("complexity") if meta.get("complexity") in TIERS else None
            complexity = _coding_complexity(role, complexity)
            raw = meta.get("touches") or []
            touches = [str(x).strip() for x in (raw if isinstance(raw, list) else [raw]) if str(x).strip()]
            extra = {"touches": touches} if touches else {}
            risk = meta.get("risk") if meta.get("risk") in RISKS else parent.meta.get("risk")
            if risk in RISKS:
                extra["risk"] = risk
            then_roles = _coding_roles(meta.get("then"))
            if then_roles:
                extra["then_roles"] = then_roles
            areas = _brain_areas(meta.get("brain_areas"))
            if areas:
                extra["brain_areas"] = areas
            kind = normalize_kind(meta.get("kind")) or parent.kind  # a part without its own kind inherits the parent's
            if parent.requested_by:
                extra["requested_by"] = parent.requested_by
            if meta.get("hotfix") is True or parent.hotfix:  # a split part of a hotfix stays a hotfix
                extra["hotfix"] = True
            prio, note = _child_priority(meta, parent)
            reason = " ".join(str(meta.get("split_reason") or "").split())[:300]
            if reason:
                extra["split_reason"] = reason
            no_proof = meta.get("no_proof")
            if isinstance(no_proof, str) and no_proof.strip():
                extra["no_proof"] = " ".join(no_proof.split())[:300]
            nt = self.board.create(
                str(meta.get("title") or f"Part of {parent.id}"), body, status="planned", role=role,
                priority=prio, parent=parent.id,
                depends_on=list(parent.depends_on), complexity=complexity, kind=kind, **extra,
            )
            if note:
                self.board.update(nt.id, log=note)
            mapping[key] = nt.id
        for key, meta, _ in pending:
            deps = meta.get("depends_on") or []
            deps = deps if isinstance(deps, list) else [deps]
            mapped = [mapping.get(str(d).zfill(2), mapping.get(str(d))) for d in deps]
            extra = [d for d in mapped if d]
            if extra:
                nt = self.board.get(mapping[key])
                self.board.update(nt.id, depends_on=list(dict.fromkeys(nt.depends_on + extra)))
        ships: dict[str, list[str]] = {}
        for key, meta, _ in pending:  # file numbers -> new ids, symmetric (a ships with b = b ships with a)
            raw = meta.get("ships_with") or []
            for d in (raw if isinstance(raw, list) else [raw]):
                other = mapping.get(str(d).strip().zfill(2), mapping.get(str(d).strip()))
                if other and other != mapping[key]:
                    ships.setdefault(mapping[key], []).append(other)
                    ships.setdefault(other, []).append(mapping[key])
        for tid, partners in ships.items():
            # depends_on waits for `done`, which a partner only reaches together with this ticket: drop it
            deps = [d for d in self.board.get(tid).depends_on if d not in partners]
            self.board.update(tid, ships_with=sorted(set(partners)), depends_on=deps)
        return list(mapping.values())

    def _has_commits(self, repo: Path, t: Ticket) -> bool:
        try:
            base = self._base_ref(t)
            branch = t.meta.get("branch")  # harvested into the host repo just before
            return int(gitops.git("rev-list", "--count", f"{base}..refs/heads/{branch}", cwd=self.cfg.repo) or 0) > 0
        except gitops.GitError:
            return False

    def _out_of_turns(self, t: Ticket, role: str, run: dict, stats: Any, out: Path, repo: Path,
                      handoff: Path, start_head: str = "") -> bool | str:
        """A run ended with error_max_turns. True: continued (no failed attempt, same tier). A string: no
        progress too often, the reason for the normal failure path (`_fail`). Progress: new handoff text, or
        (coding roles) a branch head that moved since this run started (`start_head`, read before the harvest)."""
        tid = t.id
        text = handoff.read_text().strip() if handoff.exists() else ""
        digest = hashlib.sha1(text.encode()).hexdigest()[:12] if text else ""
        head = ""
        if role in CODING_ROLES and repo.exists():
            try:
                head = gitops.git("rev-parse", "HEAD", cwd=repo).strip()
            except gitops.GitError:
                head = ""
        progress = bool((digest and digest != t.meta.get("last_handoff_hash"))
                        or (head and start_head and head != start_head))
        stalled = 0 if progress else int(t.meta.get("stalled") or 0) + 1
        n = int(t.meta.get("continuations") or 0)
        up = self._stall_escalation(t, role, run) if (not progress and n < MAX_CONTINUATIONS) else None
        if up:
            stalled = 0
        if n >= MAX_CONTINUATIONS or stalled >= 2:
            self.board.update(tid, continuations=0, stalled=0)
            return f"out of turns {n + 1} times without progress" if stalled >= 2 else \
                f"out of turns {n + 1} times (limit {MAX_CONTINUATIONS} continuations)"
        if not text:
            try:
                tail = "\n".join(transcript.render(out / "stream.jsonl").splitlines()[-40:])
            except Exception:
                tail = ""
            self.board.add_handoff(tid, "coordinator", (
                f"# {tid} · coordinator\n## The previous {role} run ran out of turns and left no handoff\n"
                f"Check the branch and the earlier handoffs, then carry on. Last steps of its transcript:\n\n"
                f"```\n{tail}\n```\n"))
        self.store.update_run(run["id"], status="finished", outcome="max_turns_continue")
        self.store.event("run_finished", f"{role} run {run['id']}: max_turns_continue (${stats.cost_usd:.2f})", tid)
        self.board.update(tid, continuations=n + 1, stalled=stalled, last_handoff_hash=digest or t.meta.get("last_handoff_hash") or "",
                          log=f"{role}: run {run['id']} out of turns -> continued ({n + 1}/{MAX_CONTINUATIONS})")
        if up:
            self.board.update(tid, min_tiers=up[0], min_tier="", floor_why=up[1])
            self._decide("continue", f"out of turns without progress -> escalated to {up[2]}",
                         f"{role} run {run['id']} used all its turns without progress on {up[3]}; "
                         f"the next run uses {up[2]}", tid, {"role": role})
            return True
        self._decide("continue", f"out of turns -> continued ({n + 1}/{MAX_CONTINUATIONS})",
                     f"{role} run {run['id']} used all its turns; same role and model run again", tid, {"role": role})
        return True

    def _stall_escalation(self, t: Ticket, role: str, run: dict) -> tuple[dict, dict, str, str] | None:
        """A stalled run (out of turns, no progress) moves the next run of `role` one tier up (T-358).
        (min_tiers, floor_why, next model, stalled model), or None: escalation off, fixed or unknown model, top tier."""
        m = self.cfg.models
        if not m.escalate:
            return None
        used = str(run["model"] or "")
        idx = next((i for i, x in enumerate(TIERS) if m.model(x) == used), None)
        if idx is None or idx >= len(TIERS) - 1:
            return None
        if str(t.meta.get("model") or "auto") != "auto" or self.cfg.roles[role].model != "auto":
            return None
        floors = dict(t.meta.get("min_tiers") or {})
        floors[role] = TIERS[idx + 1]
        fw = dict(t.meta.get("floor_why") or {}) if isinstance(t.meta.get("floor_why"), dict) else {}
        fw[role] = "out of turns without progress"
        return floors, fw, m.model(TIERS[idx + 1]), used

    def _after_coding(self, t: Ticket, result: dict, workdir: Path, run_id: int) -> None:
        if t.meta.get("continuations"):
            self.board.update(t.id, continuations=0)
        branch = t.meta.get("branch")
        if not branch or not gitops.ref_exists(self.cfg.repo, f"refs/heads/{branch}"):
            self._fail(t, t.role, "no branch with commits was produced")
            return
        base = self._base_ref(t)
        count = int(gitops.git("rev-list", "--count", f"{base}..refs/heads/{branch}", cwd=self.cfg.repo) or 0)
        if count == 0:
            self._fail(t, t.role, "finished without any commits")
            return
        self._collect_proof(t, t.role, run_id, workdir / "out", result)
        rest = _coding_roles(t.meta.get("then_roles"))
        if rest:
            nxt = rest[0]
            self._decay_floor(t, t.role)
            self.board.update(t.id, status=t.status, role=nxt, then_roles=rest[1:], attempts=0,
                              log=f"{t.role}: {count} commit(s) on {branch}, {nxt} continues")
            return
        if not self._proof_gate(t, t.role):
            return
        self._size_check(t, base, branch)
        skip = self._solo_skip(t)
        if skip:
            self._decide("lane", "solo", f"small, normal-risk ticket on the solo lane: reviewer skipped "
                         f"(lane.solo_review={self.cfg.lane.solo_review})", t.id)
            self._pass(t, t.role, f"{t.role}: {count} commit(s) on {branch}, solo lane: no review", target=skip)
            return
        self._pass(t, t.role, f"{t.role}: {count} commit(s) on {branch}", to_label="to review")

    def _size_check(self, t: Ticket, base: str, branch: str) -> None:
        """No-AI size note: files the ticket grew past `code.max_file_lines`. Advisory; never raises or blocks."""
        try:
            found = codesize.growth(self.cfg.repo, base, f"refs/heads/{branch}", self.cfg.code)
            if not found:
                return
            if not self._solo_skip(t):
                self.board.add_handoff(t.id, "coordinator", codesize.note(found, t.hotfix, t.id))
            self._decide("size", "grew", f"{len(found)} file(s) grew past code.max_file_lines", t.id,
                         {"files": [f.path for f in found]})
        except Exception as e:  # noqa: BLE001
            self.store.event("size_check_error", f"size check failed: {e}", t.id)

    def _solo(self, t: Ticket) -> bool:
        """The ticket takes the solo lane: `lane.solo` is on, `complexity: small`, `risk: normal`, not a hotfix (no AI)."""
        return (bool(self.cfg.lane.solo) and t.meta.get("complexity") == "small" and not t.hotfix
                and str(t.meta.get("risk") or "normal") == "normal")

    def _solo_skip(self, t: Ticket) -> str | None:
        """The stage after the reviewer when a solo ticket skips it, else None."""
        if not self._solo(t) or self.cfg.lane.solo_review == "always":
            return None
        nxt = self.cfg.workflow.get(self._stage(t, t.role).on_pass)
        if nxt is None or nxt.kind != "agent" or nxt.roles != ["reviewer"]:
            return None
        return nxt.on_pass

    def _after_reviewer(self, t: Ticket, result: dict, workdir: Path) -> None:
        if result.get("verdict") == "approve":
            self._pass(t, "reviewer", "reviewer: approved")
        else:
            kind = "docs" if result.get("blocking_kind") == "docs" else "code"  # absent/invalid = code
            self._reject(t, "reviewer", "reviewer requested changes", kind=kind)

    def _after_tester(self, t: Ticket, result: dict, workdir: Path) -> None:
        if result.get("verdict") == "pass":
            if not self._start_check(t):
                self._pass(t, "tester", "tester: passed")
        else:
            self._judge(t.id, "reviewer", 0)  # the reviewer approved what the tester then rejected
            self._reject(t, "tester", "tests failed")

    def _after_custom(self, t: Ticket, result: dict, stage: Stage) -> None:
        """A run of a role without built-in result handling: `verdict` approve/pass (or none) passes, else fails."""
        verdict = str(result.get("verdict") or "pass").lower()
        who = stage.roles[0] if stage.roles else stage.id
        if stage.tool == "command":
            who = stage.id
        if verdict in ("approve", "pass"):
            self._pass(t, who, f"{who}: done")
        else:
            self._reject(t, who, f"{who} sent it back ({verdict})")
