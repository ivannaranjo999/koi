"""The builder: what happens after its run: a split, a bug that is none, or a plan and its build."""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any

from koi import investigation, risk
from koi.board import Ticket, normalize_kind
from koi.config_models import TIERS
from koi.engine_parts.common import _brain_areas, _coding_complexity


class BuilderMixin:
    def _after_builder(self, t: Ticket, result: dict, workdir: Path, run_id: int) -> None:
        t = self.board.get(t.id)
        self._keep_summary(workdir)
        tickets = any((workdir / "out" / "tickets").glob("*.md"))
        if t.origin == "backlog" and not self._has_plan(t):
            commits = self._has_commits(workdir / "repo", t)
            not_a_bug = investigation.normalize_resolution(result.get("resolution")) == "not_a_bug"
            if tickets or (not_a_bug and not commits):
                if commits:
                    self._once("unused", lambda: self.store.event(
                        "builder_split", "builder split; branch left unused", t.id))
                self._split_from(t, result, workdir)
                return
        elif tickets:
            self._once("ignored", lambda: self.store.event(
                "builder_tickets_ignored",
                "builder wrote ticket files for a ticket that is already planned; ignored", t.id))
        meta = self._plan_meta(t, result)
        if "plan_touches" not in t.meta:  # the plan from before the first build run, [] = none; a build run lists
            meta["plan_touches"] = list(t.touches)  # what it changed, and that never widens the plan (damage gate)
        self.board.update(t.id, **meta)
        unreasoned = risk.rated(result)[1]
        if unreasoned:
            self._once("risk", lambda: self.board.update(t.id, log=unreasoned) and None)
        self._after_coding(self.board.get(t.id), result, workdir, run_id, "builder")

    def _has_plan(self, t: Ticket) -> bool:
        """Re-planned, or a planner left a handoff (an old ticket, or a planner role of your own): built, never split."""
        return bool(t.meta.get("replans")) or any(h.stem.endswith("-planner") for h in self.board.handoffs(t.id))

    def _keep_summary(self, workdir: Path) -> None:
        summary = workdir / "out" / "project-summary.md"
        if summary.exists():
            shutil.copy(summary, self.board.summary_path)

    def _split_from(self, t: Ticket, result: dict, workdir: Path) -> bool:
        """What the builder may do instead of building: close as not a bug, or split into new tickets.
        Also keeps its project summary and investigation. True: the ticket is dealt with."""
        out = workdir / "out"
        self._keep_summary(workdir)
        found = investigation.read(out)
        if found:
            self._once("investigation", lambda: self.board.set_body(
                t.id, investigation.with_section(self.board.get(t.id).body, found),
                log="builder: investigation recorded") and None)
        new_files = sorted((out / "tickets").glob("*.md"))
        if not new_files and investigation.normalize_resolution(result.get("resolution")) == "not_a_bug":
            why = str(result.get("summary") or "").strip() or "no explanation given"
            self.board.update(t.id, status="done", resolution="not_a_bug", attempts=0,
                              log="builder: closed as not a bug")
            self._decide("investigate", "not_a_bug", why, t.id)
            self.notify(f"{t.id} “{t.title}” was closed as not a bug: {why}", t.id, kind="planned")
            return True
        if not new_files:
            return False
        created = self._import_tickets(t, new_files)
        self.board.update(t.id, status="split", attempts=0, log=f"builder: split into {', '.join(created)}")
        reasons = [str(self.board.get(c).meta.get("split_reason") or "") for c in created]
        reasons = list(dict.fromkeys(r for r in reasons if r))  # children usually share one reason
        why = " / ".join(reasons) if reasons else "no reason given"
        self._decide("split", "split", why, t.id, {"children": created})
        self.notify(f"{t.id} “{t.title}” was split into {', '.join(created)}", t.id, kind="planned")
        return True

    def _plan_meta(self, t: Ticket, result: dict) -> dict[str, Any]:
        """Board fields from a planning result: complexity (always present), risk, touches, brain_areas, kind."""
        complexity = result.get("complexity") if result.get("complexity") in TIERS else t.meta.get("complexity")
        meta: dict[str, Any] = {"complexity": _coding_complexity(complexity)}
        rating = risk.rated(result)[0]
        if rating:
            meta.update(rating)
            if "risk_reason" in t.meta:  # an earlier reason goes with the earlier rating
                meta.setdefault("risk_reason", "")
        touches = result.get("touches")
        if isinstance(touches, list) and any(str(x).strip() for x in touches):
            meta["touches"] = [str(x).strip() for x in touches if str(x).strip()]
        areas = _brain_areas(result.get("brain_areas"))
        if areas:
            meta["brain_areas"] = areas
        kind = normalize_kind(result.get("kind"))
        if kind and self.board.get(t.id).kind != "bug":  # a human's `bug` is never downgraded
            meta["kind"] = kind
        cause = self.board.resolve(str(result.get("caused_by") or ""))
        if re.fullmatch(r"T-\d+", cause) and cause != t.id and not t.meta.get("caused_by"):
            meta["caused_by"] = cause  # the merged ticket a bug comes from (damage_report)
        return meta
