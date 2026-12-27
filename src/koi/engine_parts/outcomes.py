"""Stage outcomes of Engine: what happens after the planner, coder, reviewer, tester and custom stages."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any
from koi import transcript
from koi import codesize, executors, gitops, house_rules, run_recovery, run_redact, ticket_ids
from koi.board import Ticket, normalize_kind, parse as parse_ticket
from koi.config import TIERS
from koi.workflow import END, Stage
from koi.engine_parts.common import BUILD_ROLES, CODING_ROLES, MAX_CONTINUATIONS, RISKS, _brain_areas, _child_priority, _coding_complexity, _coding_roles


class OutcomesMixin:
    # ------------------------------------------------------------ transitions
    def _after_planner(self, t: Ticket, result: dict, workdir: Path) -> None:
        if self._split_from(t, result, workdir, "planner"):
            return
        next_role = result.get("next_role") if result.get("next_role") in CODING_ROLES else "programmer"
        role = t.role if t.role in CODING_ROLES else next_role
        chain = _coding_roles(result.get("build_roles"))
        then_roles: list[str] = []
        if chain:
            role, then_roles = chain[0], chain[1:]
        status = self._after_plan_status(t)
        extra = self._plan_meta(t, result, role)
        complexity = extra.pop("complexity")
        if "plan_touches" in t.meta and "touches" in extra:
            extra["plan_touches"] = list(extra["touches"])  # a new plan replaces the one from before a builder's run
        if result.get("hotfix") is True and not self.board.get(t.id).meta.get("branch"):
            extra["hotfix"] = True  # a branch already cut from the work branch cannot switch lanes
        self._once("single", lambda: self._decide(
            "split", "single", str(t.meta.get("split_reason") or "") or "single ticket", t.id))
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
            if parent.meta.get("pipeline"):
                extra["pipeline"] = parent.meta["pipeline"]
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
            title = str(meta.get("title") or f"Part of {parent.id}")
            made = self._finishing and self._finishing.child(parent.id, title)  # koi was killed during the split
            nt = made or self.board.create(
                title, body, status="planned", role=role,
                priority=prio, parent=parent.id,
                depends_on=list(parent.depends_on), complexity=complexity, kind=kind, **extra,
            )
            if note:
                self._once(f"note {nt.id}", lambda: self.board.update(nt.id, log=note) and None)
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
            self.board.update(tid, ships_with=sorted(set(partners), key=ticket_ids.sort_key), depends_on=deps)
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
        if role in BUILD_ROLES and repo.exists():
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
                clean = run_redact.cleaner(self.cfg)
                tail = "\n".join(transcript.render(out / "stream.jsonl", thoughts=False, clean=clean).splitlines()[-40:])
            except Exception:  # also when the secrets cannot be read: no tail rather than one with secrets
                tail = ""
            self.board.add_handoff(tid, "coordinator", (
                f"# {tid} · coordinator\n## The previous {role} run ran out of turns and left no handoff\n"
                f"Check the branch and the earlier handoffs, then carry on. Last steps of its transcript:\n\n"
                f"```\n{tail}\n```\n"))
        self.store.update_run(run["id"], status="finished", outcome="max_turns_continue")
        run_recovery.finished_event(self, run, "max_turns_continue", stats)
        floors = {"min_tiers": up[0], "min_tier": "", "floor_why": up[1]} if up else {}
        self.board.update(tid, continuations=n + 1, stalled=stalled, **floors, last_handoff_hash=digest or t.meta.get("last_handoff_hash") or "",
                          log=f"{role}: run {run['id']} out of turns -> continued ({n + 1}/{MAX_CONTINUATIONS})")
        if up:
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
        names = m.names(dict(run).get("tool") or executors.DEFAULT)
        idx = names.index(used) if used in names else None
        if idx is None or idx >= len(TIERS) - 1:
            return None
        if str(t.meta.get("model") or "auto") != "auto" or self.cfg.roles[role].model != "auto":
            return None
        floors = dict(t.meta.get("min_tiers") or {})
        floors[role] = TIERS[idx + 1]
        fw = dict(t.meta.get("floor_why") or {}) if isinstance(t.meta.get("floor_why"), dict) else {}
        fw[role] = "out of turns without progress"
        return floors, fw, names[idx + 1] or "the tool's default model", used

    def _after_coding(self, t: Ticket, result: dict, workdir: Path, run_id: int, role: str | None = None) -> None:
        role = role or t.role
        if t.meta.get("continuations"):
            self.board.update(t.id, continuations=0)
        if result.get("design") is True and not t.meta.get("design"):  # never taken back: it only adds a question
            self.board.update(t.id, design=True, log=f"{role}: marked as a design change")
        branch = t.meta.get("branch")
        if not branch or not gitops.ref_exists(self.cfg.repo, f"refs/heads/{branch}"):
            self._fail(t, role, "no branch with commits was produced")
            return
        base = self._base_ref(t)
        count = int(gitops.git("rev-list", "--count", f"{base}..refs/heads/{branch}", cwd=self.cfg.repo) or 0)
        if count == 0:
            self._fail(t, role, "finished without any commits")
            return
        self._once("proof", lambda: self._collect_proof(t, role, run_id, workdir / "out", result))
        if not self._once("damage", lambda: self._damage_gate(t, role, run_id, base, branch, result)):
            return
        rest = _coding_roles(t.meta.get("then_roles"))
        if rest:
            nxt = rest[0]
            self._once("floor", lambda: self._decay_floor(t, t.role))
            self.board.update(t.id, role=nxt, then_roles=rest[1:], attempts=0,
                              log=f"{role}: {count} commit(s) on {branch}, {nxt} continues")
            return
        if not self._once("proof_gate", lambda: self._proof_gate(t, role)):  # passing it resets what it counts
            return
        self._once("size", lambda: self._size_check(t, base, branch))
        skip = self._solo_skip(t)
        if skip:
            self._once("lane", lambda: self._decide(
                "lane", "solo", f"small, normal-risk ticket on the solo lane: reviewer skipped "
                f"(lane.solo_review={self.cfg.lane.solo_review})", t.id))
            self._pass(t, role, f"{role}: {count} commit(s) on {branch}, solo lane: no review", target=skip)
            return
        self._pass(t, role, f"{role}: {count} commit(s) on {branch}", to_label="to review")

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
            why = "reviewer requested changes"
            if broken := house_rules.violated(result.get("house_rules"), house_rules.load(self.cfg)[0]):
                kind, why = "code", f"{why} (house rule: {', '.join(broken)})"
            self._reject(t, "reviewer", why, kind=kind)

    def _after_tester(self, t: Ticket, result: dict, workdir: Path) -> None:
        if result.get("verdict") == "pass":
            if not self._once("check", lambda: self._start_check(t)):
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
