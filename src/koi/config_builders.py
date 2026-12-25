"""Build and check the sections of a project yaml that need more than `config_build.build` (re-exported by config.py).

Each builder takes the raw yaml value and returns the section, or raises ValueError naming the bad key.
"""

from __future__ import annotations

from typing import Any

from koi import executors, skills as skills_mod
from koi.config_build import build as _build
from koi.config_sections import (ISSUE_EVENTS, PROOF_MODES, IssuesConfig, McpConfig, PlannerConfig, ProofConfig,
                                 SkillsConfig, default_skill_roles)
from koi.questions import MODES as QUESTION_MODES
from koi.workflow import Workflow, parse_workflow, validate


def _build_mcp(raw: Any) -> McpConfig:
    m = _build(McpConfig, raw)
    if m.servers is None:
        m.servers = {}
    if m.health_on_down not in ("wait", "fail"):
        raise ValueError(f"mcp.health_on_down must be wait or fail, not {m.health_on_down!r}")
    m.parsed()  # raises ValueError naming the bad server
    return m


def _build_skills(raw: Any) -> SkillsConfig:
    s = _build(SkillsConfig, raw)
    if s.roles is None:
        s.roles = {}
    if isinstance(s.roles, dict):
        defaults = default_skill_roles(skills_mod.discover())
        s.roles = {**defaults, **s.roles}  # a role set by the user (even `[]`) replaces the default
    errors = skills_mod.check_roles(s.roles)
    if errors:
        raise ValueError("invalid skills: " + "; ".join(errors))
    return s


def _build_workflow(raw: Any, servers: dict | None = None, skills: Any = None) -> Workflow:
    wf = parse_workflow(raw)
    errors = validate(wf, servers, skills)
    if errors:
        raise ValueError("invalid workflow: " + "; ".join(errors))
    return wf


def _legacy_billing(data: Any) -> Any:
    """`billing.pace_margin_week` (before T-297) maps to pace_week_full=margin, pace_week_slow=margin+0.05."""
    if not isinstance(data, dict) or "pace_margin_week" not in data:
        return data
    data = dict(data)
    m = data.pop("pace_margin_week")
    if isinstance(m, bool) or not isinstance(m, (int, float)) or not 0 <= m <= 1:
        raise ValueError("billing.pace_margin_week must be a number between 0 and 1")
    data.setdefault("pace_week_full", m)
    data.setdefault("pace_week_slow", min(m + 0.05, 1))
    return data


def _yaml_off(value: Any) -> Any:
    """YAML 1.1 reads an unquoted `off` as False; enum modes take it as "off"."""
    return "off" if value is False else value


def _build_proof(raw: Any) -> ProofConfig:
    p = _build(ProofConfig, raw)
    p.mode = _yaml_off(p.mode)
    if p.mode not in PROOF_MODES:
        raise ValueError(f"proof.mode must be one of {', '.join(PROOF_MODES)}, not {p.mode!r}")
    return p


def _build_planner(raw: Any) -> PlannerConfig:
    p = _build(PlannerConfig, raw)
    if p.questions not in QUESTION_MODES:
        raise ValueError(f"planner.questions must be one of {', '.join(QUESTION_MODES)}, not {p.questions!r}")
    return p


def _build_issues(raw: Any) -> IssuesConfig:
    i = _build(IssuesConfig, raw)
    i.mode = _yaml_off(i.mode)
    if i.mode not in ("off", "mirror"):
        raise ValueError(f"issues.mode must be off or mirror, not {i.mode!r}")
    if i.provider not in ("", "github", "gitea", "gitlab", "forgejo"):
        raise ValueError(f"issues.provider must be github, gitea, gitlab or empty, not {i.provider!r}")
    bad = [e for e in i.events if e not in ISSUE_EVENTS]
    if bad:
        raise ValueError(f"unknown issues.events: {', '.join(map(str, bad))} (known: {', '.join(ISSUE_EVENTS)})")
    return i


def _build_tool_limits(raw) -> dict[str, dict[str, int]]:
    """`tool_limits: {codex: {runs_per_day: 20}}`; absent = no cap. Unknown tools or keys are errors."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("tool_limits must be a mapping of tool name to limits")
    out: dict[str, dict[str, int]] = {}
    for tool, lim in raw.items():
        if tool not in executors.names():
            raise ValueError(f"tool_limits: unknown tool {tool!r}; known: {', '.join(executors.names())}")
        if not isinstance(lim, dict) or set(lim) - {"runs_per_day"}:
            raise ValueError(f"tool_limits.{tool} must be a mapping with only `runs_per_day`")
        n = lim.get("runs_per_day")
        if n is not None and (isinstance(n, bool) or not isinstance(n, int) or n < 1):
            raise ValueError(f"tool_limits.{tool}.runs_per_day must be a whole number of at least 1 (got {n!r})")
        out[tool] = {"runs_per_day": n} if n is not None else {}
    return out
