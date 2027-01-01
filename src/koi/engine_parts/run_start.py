"""Run start of Engine: stage context, skeleton copy, start_run."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any
from koi import fixed_values, mcp_health
from koi import mcp as mcp_mod, skill_runs, skills as skills_mod
from koi import effort as effort_mod, knowledge, modelstats, mount_copy, mounts, remote_data
from koi import brain as brain_mod
from koi import stagectx
from koi import runner_health
from koi import executors, gitops, gitworkspace, house_rules, local_ai, prompts, role_defaults, role_shell
from koi import arch_review, package_cache, pause as pause_mod, paths, proof, ui_work, verify_env
from koi import image_prompt, project_kind, sent_back, small_changes
from koi.executors import credentials
from koi.board import Ticket
from koi.config_models import TIERS
from koi.config_models import shown
from koi.runners import RunSpec
from koi.runners import app as app_service
from koi.workflow import END
from koi.engine_parts.common import BUILD_ROLES, RUN_COPIES, _now, building_status


class RunStartMixin:
    def _write_stage_context(self, t: Ticket, ctx: Path, repo: Path, base: str, tool: str) -> tuple[bool, bool]:
        """Write ctx/stages.md and ctx/skeleton.md (no AI, capped); returns which were written."""
        if tool == "command":
            return False, False
        has_stages = has_code = False
        try:
            text = stagectx.stage_summary(self.board.handoffs(t.id))
            if text:
                (ctx / "stages.md").write_text(text)
                has_stages = True
            touches = t.meta.get("touches")
            files = [str(x) for x in touches] if isinstance(touches, list) else []
            if not files:
                try:
                    files = gitops.git("diff", "--name-only", f"{base}...HEAD", cwd=repo, check=False).splitlines()
                except Exception:
                    files = []
            text = stagectx.skeleton(repo, files)
            if text:
                (ctx / "skeleton.md").write_text(text)
                has_code = True
        except Exception as e:  # context is a bonus, never stops a run
            self.store.event("stage_context_error", f"could not write stage context: {e}", t.id)
        return has_stages, has_code

    def _copy_skeleton(self, t: Ticket, ctx: Path) -> int:
        """Copy the skeleton files of the ticket's brain areas into ctx/skeleton/; returns bytes copied."""
        areas = t.meta.get("brain_areas") or []
        src = self.cfg.dir / "skeleton"
        if not (isinstance(areas, list) and areas and src.is_dir()):
            return 0
        wanted = {str(a).strip().lower() for a in areas}
        total = 0
        for f in sorted(src.glob("*.md")):
            size = f.stat().st_size
            if f.stem.lower() in wanted and total + size <= fixed_values.BRAIN_MAX_CONTEXT_BYTES:
                (ctx / "skeleton").mkdir(exist_ok=True)
                shutil.copy(f, ctx / "skeleton" / f.name)
                total += size
        return total

    def _design_guide(self, t: Ticket, role: str) -> str:
        """The design guide for a coding run of a ticket that changes a user interface, else ''."""
        if not ui_work.gives_guide(role):
            return ""
        try:
            return ui_work.design_guide() if ui_work.is_ui(t) else ""
        except Exception as e:  # guidance is a bonus, never stops a run
            self.store.event("skills_error", f"could not add the design guide: {e}", t.id)
            return ""

    def _label_pipeline(self, t: Ticket) -> None:
        """Record the workflow a ticket started in (`koi describe cost` compares them); written once."""
        label = self.board.get(t.id).meta.get("pipeline")
        if not label:
            label = self.cfg.workflow.name
            self.board.update(t.id, pipeline=label)
        t.meta["pipeline"] = label

    def start_run(self, t: Ticket, role: str, tool_override: str | None = None) -> int:
        self._role_cfg(role)
        stage = self._stage(t)
        if tool_override:  # fallback run: not the stage's tool, no Claude gate, kept out of Claude's learning
            executors.get(tool_override)
            tool = tool_override
        else:
            tool = self._tool(stage)
        mcp_servers = [] if tool == "command" else mcp_mod.servers_for_stage(self.cfg.mcp.parsed(), stage)
        if mcp_servers and not getattr(executors.get(tool), "mcp", False):
            raise executors.McpUnsupportedError(f"MCP unsupported for tool {tool}: stage {stage.id} lists MCP "
                                                f"servers ({', '.join(s.name for s, _ in mcp_servers)}); "
                                                "use claude or codex for it, or remove `mcp:` from the stage")
        self._label_pipeline(t)
        plan_tool = executors.DEFAULT if tool == "command" else tool  # a command has no models: its row keeps the tier's name
        model, why_model, escalated = self._model_plan(t, role, plan_tool)
        if stage.model != "auto" and stage.model in TIERS:
            model, why_model, escalated = self.cfg.models.model(stage.model, plan_tool), f"fixed by stage {stage.id}", False
        local_model, local_env, local_secrets = local_ai.run_settings(self.cfg, tool)
        if tool == local_ai.TOOL and model not in self.cfg.models.tools.get(tool, {}).values():
            # the server has its own model names: Claude's mean nothing there
            model, why_model, escalated = local_model, "local-ai: local.model", False
        effort = self._effort(t, role, tool, escalated)
        label = shown(model, tool)
        run_id = self.store.add_run(t.id, role, label, complexity=self._complexity(t),
                                    risk=str(t.meta.get("risk") or "normal"), model_reason=why_model, tool=tool,
                                    fallback=bool(tool_override), escalated=escalated, effort=effort)
        self._decide("start", role, self._start_reason(t, role), t.id, {"run": run_id, "tool": tool})
        self._decide("model", label, why_model, t.id, {"role": role, "run": run_id, **({"effort": effort} if effort else {})})
        if tool_override:
            self.store.event("fallback", f"stage {stage.id} on {tool} (fallback: "
                             f"{pause_mod.tool_name(stage.tool or self.cfg.tool)} paused)", t.id)
        workdir = self.cfg.runs_dir / f"{run_id:05d}-{t.id}-{role}"
        self.store.update_run(run_id, workdir=str(workdir))  # no handle yet: `run_recovery` ends it if koi is killed now
        try:
            for sub in ("ctx/handoffs", "out/tickets", "out/brain", "home"):
                (workdir / sub).mkdir(parents=True, exist_ok=True)

            branch = None
            if role != arch_review.ROLE:  # it only reads the code
                branch = t.meta.get("branch") or f"koi/{t.id}-{t.path.stem.split('-', 2)[-1]}"[:60]
            base = self._base_ref(t)
            author, tr = self._identity([t])
            gitworkspace.prepare_workspace(self.cfg.repo, workdir / "repo", base, branch, tr, author,
                                           remote=self.cfg.git.remote)

            ctx = workdir / "ctx"
            shutil.copy(t.path, ctx / "ticket.md")
            handoffs = []
            for h in self.board.handoffs(t.id):
                shutil.copy(h, ctx / "handoffs" / h.name)
                handoffs.append(h.name)
            has_summary = self.board.summary_path.exists()
            if has_summary:
                shutil.copy(self.board.summary_path, ctx / "project-summary.md")
            has_diff = role == "reviewer"
            has_brain = False
            brain_in_context = False  # Brief.md was copied: the run had the brain (for `koi get cost`)
            has_staged = False  # this ticket's staged brain notes (not applied yet) were copied
            if self.cfg.brain.enabled:
                try:
                    areas = t.meta.get("brain_areas") or []
                    copied = brain_mod.assemble(self.cfg.brain_dir,
                                                [str(a) for a in areas] if isinstance(areas, list) else [],
                                                ctx / "brain", fixed_values.BRAIN_MAX_CONTEXT_BYTES)
                    has_brain = True
                    brain_in_context = "Brief.md" in copied
                except Exception as e:  # a brain problem never stops a run
                    self.store.event("brain_error", f"could not assemble brain: {e}", t.id)
                try:
                    has_staged = bool(brain_mod.copy_staged(self.cfg.brain_pending_dir / t.id,
                                                            ctx / "brain-staged"))
                except Exception as e:  # a brain problem never stops a run
                    shutil.rmtree(ctx / "brain-staged", ignore_errors=True)  # no partial set
                    self.store.event("brain_error", f"could not copy staged brain notes: {e}", t.id)
            has_skeleton = has_attention = False
            if self.cfg.brain.enabled:
                try:
                    size = self._copy_skeleton(t, ctx)
                    has_skeleton = size > 0
                    if has_skeleton:
                        self.store.event("skeleton_context", f"{size} skeleton bytes in {role} run {run_id}", t.id)
                    att = self.cfg.dir / "brain-attention.md"
                    if att.is_file():
                        shutil.copy(att, ctx / "brain-attention.md")
                        has_attention = True
                except Exception as e:  # never stops a run
                    shutil.rmtree(ctx / "skeleton", ignore_errors=True)
                    self.store.event("brain_error", f"could not copy skeleton: {e}", t.id)
            has_stages, has_code_skeleton = self._write_stage_context(t, ctx, workdir / "repo", base, tool)
            has_scan = self._write_architecture(t, role, ctx, workdir / "repo")
            if role == "reviewer":
                try:
                    proof.copy_latest(paths.proofs_dir(self.cfg.name) / t.id, ctx / "proof")
                except Exception as e:  # noqa: BLE001  never stops a run
                    self.store.event("proof_error", f"could not copy proof: {e}", t.id)
            if has_diff:
                (ctx / "diff.patch").write_text(gitworkspace.diff(workdir / "repo"), encoding="utf-8", newline="")

            run_skills: list = []
            if tool != "command":  # copy only the assigned skills; agents read them by path from ctx/skills/
                try:
                    run_skills = skills_mod.install(skills_mod.for_stage(self.cfg, stage, role), ctx / "skills")
                except OSError as e:  # never stops a run
                    shutil.rmtree(ctx / "skills", ignore_errors=True)
                    self.store.event("skills_error", f"could not copy skills: {e}", t.id)
            mcp_doc = mcp_rules = None
            secrets = credentials.secret_env(tool, self.cfg.billing.mode) + local_secrets
            if mcp_servers:  # exactly the stage's servers; names of their secrets only, never values
                allowed = self.cfg.mcp.parsed()
                mcp_doc = mcp_mod.build_config(allowed, stage)
                mcp_rules = mcp_mod.tool_rules(allowed, stage)
                secrets += [n for n in mcp_mod.secret_names(allowed, stage) if n not in secrets]
                (ctx / "mcp.json").write_text(json.dumps(mcp_doc, indent=2) + "\n")
            if stage.max_turns:  # an explicit stage cap is used verbatim
                max_turns, cap_why = stage.max_turns, "stage max_turns"
            else:
                try:
                    max_turns, cap_why = modelstats.turn_cap(self.store, role, self._complexity(t),
                                                             role_defaults.turns(role), tool=tool)
                except Exception as e:  # learning must never stop a run from starting
                    max_turns, cap_why = role_defaults.turns(role), f"role cap ({e})"
            spec = RunSpec(
                run_id=run_id, ticket_id=t.id, role=role, model=model, workdir=workdir,
                mcp=mcp_doc, mcp_rules=mcp_rules,
                tools=[],  # set below: the rules name the run's own folder
                max_turns=max_turns, tool=tool, effort=effort_mod.flag(effort),
                command=stage.command if tool == "command" else None,
                max_budget_usd=None if tool == "command" else self.budget.run_budget_usd(t.id),
                secret_env=secrets,
                auth_files=[(str(h), r) for h, r in credentials.auth_files(tool)],
                env={**self._agent_env(t.id, role, author), **local_env},
                package_cache=package_cache.for_run(self.cfg),
            )
            root = self.runner.agent_root(spec)
            spec.tools = role_shell.tools_for(role, self.cfg.roles[role].tools, stage.tools, self.cfg.commands.verify, root)
            if tool != "command":
                spec.project_env = verify_env.for_run(self.cfg, f"{root}/repo", (*spec.env, *spec.secret_env))
                (ctx / "system.md").write_text(prompts.system_prompt(
                    stage.roles if len(stage.roles) > 1 else role, self.cfg.roles_dir))
            has_data, notes, has_rules = False, [], False
            if tool != "command":
                spec.mounts, has_data = mounts.for_run(self.cfg, workdir, root,
                                                       lambda kind, msg: self.store.event(kind, msg, t.id),
                                                       remote_data.copies(self.cfg, self.store))
                notes = knowledge.for_run(self.cfg, workdir, lambda kind, msg: self.store.event(kind, msg, t.id))
                has_rules = house_rules.for_run(self.cfg, ctx, lambda kind, msg: self.store.event(kind, msg, t.id))
                spec.read_dirs = [knowledge.FOLDER] if notes else []
            spec.app_command, spec.app_url = app_service.for_run(
                self.cfg.runner, tool, lambda kind, msg: self.store.event(kind, msg, t.id))
            browser = self._image_browser() if tool != "command" else None
            guide = "" if tool == "command" else self._design_guide(t, role)
            small = "" if tool == "command" or role == arch_review.ROLE else small_changes.for_run(
                self.cfg, workdir / "repo", role, "refs/remotes/origin/main",
                lambda kind, msg: self.store.event(kind, msg, t.id), self._tell_old_failures(t, ctx, root))
            image_tools = "" if small or tool == "command" else image_prompt.with_tools(self.cfg)
            (ctx / "prompt.md").write_text("" if tool == "command" else
                prompts.user_prompt(role, t.id, root, handoffs, has_summary, branch, has_diff, has_brain,
                                    has_staged_brain=has_staged,
                                    has_skeleton=has_skeleton, has_attention=has_attention,
                                    knowledge=notes, house_rules=has_rules, has_data=has_data,
                                    data_is_original=mounts.reaches_original(spec.mounts, self.cfg),
                                    app_url=spec.app_url if spec.app_command else None,
                                    has_stages=has_stages, has_code_skeleton=has_code_skeleton, has_scan=has_scan,
                                    max_turns=spec.max_turns,
                                    mcp_servers=[(s.name, s.description) for s, _ in mcp_servers],
                                    skills=[(s.name, s.description) for s in run_skills
                                            if not (guide and s.name == ui_work.GUIDE)],  # its text is in the prompt
                                    design_guide=guide, browser=browser,
                                    followups=(prompts.is_last_ai_stage(self.cfg.workflow, stage.id)
                                               and not project_kind.small(self.cfg)),  # koi files no ideas there
                                    small_changes=small, image_tools=image_tools,
                                    proof=None if self.cfg.proof.mode == "off" or role not in BUILD_ROLES
                                    else (self.cfg.proof.run_command, self.cfg.proof.url),
                                    continued=bool(t.meta.get("continuations")),
                                    project_env=list(spec.project_env),
                                    commands=role_shell.allowed_commands(spec.tools),
                                    rules_files=[n for n in ("AGENTS.md", "CONTRIBUTING.md", "CLAUDE.md")
                                                 if (workdir / "repo" / n).is_file()]))
            handle = self.runner.start(spec)
        except Exception as e:
            self.store.update_run(run_id, status="failed", ended_at=_now(),
                                  outcome="infra" if isinstance(e, runner_health.InfraError) else "start_failed")
            mount_copy.remove_run_copies(workdir, RUN_COPIES)  # a retry gets a new folder
            raise
        skill_runs.started(self.store, run_id, t.id, [s.name for s in run_skills])
        if mcp_servers:
            try:
                known = mcp_health.load(self.store)
                for srv, _ in mcp_servers:
                    self.store.add_mcp_run(run_id, t.id, stage.id, srv.name,
                                           int((known.get(srv.name) or {}).get("schema_tokens") or 0))
            except Exception as e:  # bookkeeping only: never stops a run from starting
                self.store.event("mcp_usage_error", f"run {run_id}: {e}", t.id)
        changes: dict[str, Any] = {}
        if stage.kind == "automatic" and stage.id != END:  # pick-up stage: the work starts, the ticket moves on
            changes["status"] = stage.on_pass
        elif building := building_status(t, role, self.cfg.workflow):  # code is written in Building, not in Ideas
            changes.update(status=building, started_from=t.status)
        if branch and not t.meta.get("branch"):
            changes["branch"] = branch
        if sent_back.MARK in t.meta and "status" not in changes:  # a new status forgets it by itself
            changes[sent_back.MARK] = None  # its agent is here: nothing waits
        try:
            with self._holding_person():  # closed while the workspace was made: it stays closed, the next tick stops the run
                self.board.update(t.id, log=f"{role}: started run {run_id} ({label})", **changes)
        finally:  # last: a run with a handle is one whose ticket knows its stage and branch
            self.store.update_run(run_id, handle=handle, brain=int(brain_in_context),
                                  max_turns=None if tool == "command" else spec.max_turns)
        thinks = f", {effort} effort" if effort_mod.flag(effort) else ""
        self.store.event("run_started", f"{role} run {run_id} ({label}{thinks}, {max_turns} turns: {cap_why})", t.id)
        return run_id
