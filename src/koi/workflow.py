"""The pipeline as data: stages, presets, parsing and validation. Pure: no engine, no I/O.

Stage ids reuse the board status names, so existing ticket files stay valid.
The engine drives dispatch and transitions from it (engine.py: active_statuses, role_for, _pass, _reject).
"""
from __future__ import annotations

from dataclasses import dataclass, field, fields
from typing import Any, Iterable

from koi import executors, mcp as mcp_mod, skills as skills_mod
from koi.executors import human

KINDS = ("agent", "human", "automatic", "approve")
PERSON_KINDS = ("human", "approve")  # a ticket there waits for a person: no run, no role
WHENS = ("all", "design")  # which tickets an approve stage asks about (`when`)
CODING_ROLES = ("programmer", "uiux")  # the roles a ticket can have
BUILD_ROLES = CODING_ROLES + ("builder",)  # the roles whose runs write code on the ticket's branch
PLAN_ROLES = ("planner", "architect")  # the roles that only read the code and may file tickets: no branch
MODELS = ("auto", "small", "medium", "large")
END = "done"
NEEDS_HUMAN = "needs_human"
APPROVE_NEVER = ("ready_to_merge", "split", END, NEEDS_HUMAN, "paused", "dropped")  # statuses the engine acts on by id
PRESETS = ("default", "design", "standard", "solo", "strict", "docs-only")


# The one set of names for where a ticket IS: id -> (label, one-line description). Used by the board API,
# the workflow API, `koi status`, `koi workflow show`, notifications and docs. Ids never change.
LANES: dict[str, tuple[str, str]] = {
    "backlog": ("Ideas", "waiting for the planner"),
    "planned": ("Ready", "planned, waiting for a free agent slot"),
    "in_progress": ("Building", "the programmer is working on it"),
    "review": ("Review", "the reviewer checks the change"),
    "testing": ("Testing", "the tester runs the checks"),
    "approve": ("Your OK", "waits for your OK"),
    "ready_to_merge": ("Merging", "the change is merged into the work branch"),
    "split": ("Split", "split into smaller tickets; done when they all are"),
    "done": ("Done", "merged"),
    "needs_human": ("Needs you", "a person must decide"),
    "paused": ("Paused", "set aside, koi ignores it"),
    "dropped": ("Dropped", "will not be done"),
}


def lane_label(stage_id: str, wf: "Workflow | None" = None) -> str:
    """The display name of a stage: the LANES label, else the workflow stage's own title, else the id."""
    if stage_id in LANES:
        return LANES[stage_id][0]
    st = wf.get(stage_id) if wf else None
    return (st.title if st and st.title else None) or stage_id


@dataclass
class Stage:
    id: str
    title: str = ""
    kind: str = "agent"  # agent | human | automatic | approve
    roles: list[str] = field(default_factory=list)  # prompt files, concatenated in order
    model: str = "auto"  # auto | small | medium | large
    tools: list[str] | None = None  # allowed tools (None = the role's default)
    tool: str | None = None  # executor for this stage (None = the project's `tool`, see config.py)
    command: str | None = None  # shell command of a `tool: command` stage (no AI): exit 0 = pass, else fail
    max_turns: int | None = None
    on_pass: str = END  # stage id | done
    on_fail: str = NEEDS_HUMAN  # stage id | needs_human
    max_loops: int = 3  # how often a loop through this stage may repeat; 0 = unlimited
    skills: list | None = None  # skill names for this stage (None = the role's `skills.roles`; [] = none)
    mcp: list = field(default_factory=list)  # MCP servers this stage may use: a name or {server, allow, deny} (see mcp.py)
    when: str | None = None  # approve only: all | design (None = all)
    checklist: list | None = None  # approve only: what the person should look at, one text per line

    @property
    def waits_for_person(self) -> bool:
        return self.kind in PERSON_KINDS

    @property
    def writes_code(self) -> bool:
        return self.kind == "agent" and bool(self.roles) and self.roles[0] in BUILD_ROLES


@dataclass
class Workflow:
    stages: list[Stage] = field(default_factory=list)
    name: str = "custom"  # the preset's name; "custom" for a stage list

    @property
    def ids(self) -> list[str]:
        return [s.id for s in self.stages]

    def get(self, stage_id: str) -> Stage | None:
        return next((s for s in self.stages if s.id == stage_id), None)

    def depth(self, stage_id: str) -> int:
        """How far along the pipeline a stage is, for scheduling (further right = higher).

        Depth 0 is the planning end: everything up to and including `planned` (or only the first
        stage when there is no `planned`), and any status the workflow does not have."""
        ids = self.ids
        if stage_id not in ids:
            return 0
        base = ids.index("planned") if "planned" in ids else 0
        return max(0, ids.index(stage_id) - base)


def _s(id: str, title: str, kind: str, roles: list[str], on_pass: str, on_fail: str = NEEDS_HUMAN, **kw) -> Stage:
    return Stage(id=id, title=title, kind=kind, roles=roles, on_pass=on_pass, on_fail=on_fail, **kw)


def default_workflow() -> Workflow:
    """The `default` preset: one `builder` session from idea to checked branch, a cheap diff-only review, merge.
    An idea goes from backlog straight to review; `planned` and `in_progress` are for split parts and rework."""
    return Workflow([
        _s("backlog", "Ideas", "agent", ["builder"], "review"),
        _s("planned", "Ready", "automatic", [], "in_progress"),
        _s("in_progress", "Building", "agent", ["builder"], "review"),
        _s("review", "Review", "agent", ["reviewer", "diffreview"], "ready_to_merge", "in_progress",
           model="small"),  # no max_turns: the learned cap applies
        _s("ready_to_merge", "Merging", "human", [], END, "in_progress"),
        _s(END, "Done", "automatic", [], END),
    ], "default")


def _standard() -> Workflow:
    """The `standard` preset, which `strict` extends: a planner, a programmer, a reviewer and a tester in turn."""
    return Workflow([
        _s("backlog", "Ideas", "agent", ["planner"], "planned"),
        _s("planned", "Ready", "automatic", [], "in_progress"),
        _s("in_progress", "Building", "agent", ["programmer"], "review"),
        _s("review", "Review", "agent", ["reviewer"], "testing", "in_progress"),
        _s("testing", "Testing", "agent", ["tester"], "ready_to_merge", "in_progress"),
        _s("ready_to_merge", "Merging", "human", [], END, "in_progress"),
        _s(END, "Done", "automatic", [], END),
    ], "standard")


def _design() -> Workflow:
    """`default`, and design work (a uiux ticket, or one with screenshots) waits for a person's OK before it merges."""
    wf = default_workflow()
    i = wf.ids.index("review")
    wf.stages[i].on_pass = "approve"
    wf.stages.insert(i + 1, _s("approve", "Your OK", "approve", [], "ready_to_merge", "in_progress", when="design"))
    wf.name = "design"
    return wf


def preset(name: str) -> Workflow:
    if name == "default":
        return default_workflow()
    if name == "design":
        return _design()
    if name == "standard":
        return _standard()
    if name == "solo":
        return Workflow([
            _s("backlog", "Ideas", "agent", ["planner"], "in_progress"),
            _s("in_progress", "Building", "agent", ["programmer"], END),
            _s(END, "Done", "automatic", [], END),
        ], name)
    if name == "strict":
        wf = _standard()
        wf.name = name
        i = wf.ids.index("review")
        wf.stages[i].on_pass = "security"
        wf.stages.insert(i + 1, _s("security", "Security review", "agent", ["security"], "testing", "in_progress"))
        return wf
    if name == "docs-only":
        return Workflow([
            _s("backlog", "Ideas", "agent", ["planner"], "in_progress"),
            _s("in_progress", "Building", "agent", ["programmer"], "review"),
            _s("review", "Review", "agent", ["reviewer"], END, "in_progress"),
            _s(END, "Done", "automatic", [], END),
        ], name)
    raise ValueError(f"unknown workflow preset {name!r} (use {', '.join(PRESETS)})")


def parse_workflow(raw: Any) -> Workflow:
    """Config value → Workflow. None (no `workflow:`) → default; a string → preset; a list → stage dicts.

    In a list, a missing `on_pass` points to the next stage (the last one: done), a missing `on_fail`
    to needs_human (an approve stage: to in_progress), `kind` defaults to agent. Raises ValueError for a wrongly shaped value;
    call validate() for the structural checks.
    """
    if raw is None:
        return default_workflow()
    if isinstance(raw, str):
        return preset(raw)
    if not isinstance(raw, list):
        raise ValueError("workflow must be a preset name or a list of stages")
    known = {f.name for f in fields(Stage)}
    stages: list[Stage] = []
    for n, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            raise ValueError(f"workflow stage {n} must be a mapping")
        unknown = set(item) - known
        if unknown:
            raise ValueError(f"workflow stage {n}: unknown keys {', '.join(sorted(map(str, unknown)))}")
        if not item.get("id"):
            raise ValueError(f"workflow stage {n}: id is required")
        d = dict(item)
        d["id"] = str(d["id"])
        d.setdefault("title", d["id"])
        roles = d.get("roles", [])
        if isinstance(roles, str):
            roles = [roles]
        if not isinstance(roles, list):
            raise ValueError(f"workflow stage {d['id']}: roles must be a list")
        d["roles"] = [str(r) for r in roles]
        if d.get("tools") is not None and not isinstance(d["tools"], list):
            raise ValueError(f"workflow stage {d['id']}: tools must be a list")
        if d.get("tool") is not None and not isinstance(d["tool"], str):
            raise ValueError(f"workflow stage {d['id']}: tool must be a name such as claude")
        if d.get("command") is not None and not isinstance(d["command"], str):
            raise ValueError(f"workflow stage {d['id']}: command must be a string")
        if d.get("tool") == human.NAME:
            d = human.normalise_stage(d)  # `tool: human` is `kind: human`; checked before the rest
        for key in ("max_turns", "max_loops"):
            v = d.get(key)
            if v is not None and (isinstance(v, bool) or not isinstance(v, int)):
                raise ValueError(f"workflow stage {d['id']}: {key} must be an integer")
        if "max_loops" in d and d["max_loops"] is None:
            del d["max_loops"]
        mcp_mod.parse_uses(f"workflow stage {d['id']}", d.get("mcp"))  # shape errors
        d["mcp"] = list(d.get("mcp") or [])
        if d.get("skills") is not None:
            if not isinstance(d["skills"], list) or any(not isinstance(n, str) for n in d["skills"]):
                raise ValueError(f"workflow stage {d['id']}: skills must be a list of skill names")
            d["skills"] = list(d["skills"])
        if d.get("checklist") is not None:
            items = d["checklist"]
            if not isinstance(items, list) or any(not isinstance(x, str) or not x.strip() for x in items):
                raise ValueError(f"workflow stage {d['id']}: checklist must be a list of texts")
            d["checklist"] = [" ".join(x.split()) for x in items] or None
        if d.get("kind") == "approve":
            d["when"] = d.get("when") or "all"
            d.setdefault("on_fail", "in_progress")
        if "on_pass" not in d:
            d["on_pass"] = str(raw[n]["id"]) if n < len(raw) and isinstance(raw[n], dict) and raw[n].get("id") else END
        stages.append(Stage(**d))
    return Workflow(stages)


def removed_stages(old: Workflow, new: Workflow) -> list[str]:
    """Stage ids the old workflow has and the new one does not, in the old order."""
    keep = set(new.ids)
    return [i for i in old.ids if i not in keep]


def reachable(wf: Workflow, starts: Iterable[str]) -> set[str]:
    """Stage ids a ticket in one of `starts` can get to by on_pass and on_fail, those included."""
    ids = set(wf.ids)
    nxt = {s.id: (s.on_pass, s.on_fail) for s in wf.stages if s.id != END}
    reach, todo = set(), [s for s in starts if s in ids]
    while todo:
        cur = todo.pop()
        if cur not in reach:
            reach.add(cur)
            todo.extend(t for t in nxt.get(cur, ()) if t in ids)
    return reach


def _approve_errors(s: Stage, wf: Workflow) -> list[str]:
    """What is wrong with the approval settings of a stage (`when` and `checklist` belong to kind approve only)."""
    at = f"stage {s.id!r}: "
    if s.kind != "approve":
        return [f"{at}{key} is only used with kind approve" for key in ("when", "checklist") if getattr(s, key) is not None]
    errs = [f"{at}an approve stage waits for a person, so it cannot have {key}"
            for key in ("roles", "tool", "command", "mcp", "skills") if getattr(s, key)]
    if s.id in APPROVE_NEVER:
        errs.append(f"{at}koi uses this id itself, so it cannot be an approve stage (use another id, e.g. approve)")
    if s.when is not None and s.when not in WHENS:
        errs.append(f"{at}unknown when {s.when!r} (use {', '.join(WHENS)})")
    back = wf.get(s.on_fail)
    if back is None or not back.writes_code:
        errs.append(f"{at}on_fail must be a stage with a coding role ({', '.join(BUILD_ROLES)}), which gets your "
                    f"answer; {s.on_fail!r} is not")
    return errs


def validate(wf: Workflow, servers: dict | None = None, skills: Any = None) -> list[str]:
    """Structural errors, as readable strings (empty list = valid).

    With `servers` (the defined MCP servers, see mcp.load_servers) a stage naming an unknown server is an error."""
    errs: list[str] = []
    if not wf.stages:
        return ["workflow has no stages"]
    seen: set[str] = set()
    for s in wf.stages:
        if s.id in seen:
            errs.append(f"duplicate stage id {s.id!r}")
        seen.add(s.id)
    ids = set(seen)
    for s in wf.stages:
        if s.kind not in KINDS:
            errs.append(f"stage {s.id!r}: unknown kind {s.kind!r} (use {', '.join(KINDS)})")
        if s.model not in MODELS:
            errs.append(f"stage {s.id!r}: unknown model {s.model!r} (use {', '.join(MODELS)})")
        if s.kind == "agent" and not s.roles and s.tool != "command":
            errs.append(f"stage {s.id!r}: an agent stage needs at least one role")
        if s.tool == human.NAME:
            errs.append(f"stage {s.id!r}: tool 'human' is kind 'human' (set kind: human, no tool)")
        elif s.tool is not None and s.tool not in executors.names():
            errs.append(f"stage {s.id!r}: unknown tool {s.tool!r} (use {', '.join(executors.names())})")
        if s.tool == "command":
            if s.kind != "agent":
                errs.append(f"stage {s.id!r}: tool 'command' needs kind agent")
            if not (s.command or "").strip():
                errs.append(f"stage {s.id!r}: tool 'command' needs a command")
        elif s.command is not None:
            errs.append(f"stage {s.id!r}: command is only used with tool 'command'")
        if s.max_turns is not None and s.max_turns < 1:
            errs.append(f"stage {s.id!r}: max_turns must be 1 or more")
        if s.max_loops < 0:
            errs.append(f"stage {s.id!r}: max_loops must be 0 or more")
        if servers is not None:
            try:
                bad = mcp_mod.unknown_servers(mcp_mod.parse_uses(f"stage {s.id!r}", s.mcp), servers)
            except ValueError as e:
                errs.append(str(e))
            else:
                errs.extend(f"stage {s.id!r}: unknown mcp server {n!r} (define it in mcp.servers)" for n in bad)
        if skills is not None and s.skills:
            errs.extend(skills_mod.check_names(f"stage {s.id!r}", s.skills, skills))
        errs.extend(_approve_errors(s, wf))
        if s.id == END:
            continue
        if s.on_pass not in ids:
            errs.append(f"stage {s.id!r}: unknown on_pass target {s.on_pass!r}")
        if s.on_fail not in ids and s.on_fail != NEEDS_HUMAN:
            errs.append(f"stage {s.id!r}: unknown on_fail target {s.on_fail!r}")
    ends = [s for s in wf.stages if s.id == END]
    if not ends:
        errs.append(f"workflow needs exactly one end stage with id {END!r}")
    # reachability from the first stage
    nxt = {s.id: [t for t in (s.on_pass, s.on_fail) if t in ids] if s.id != END else [] for s in wf.stages}
    reach = reachable(wf, [wf.stages[0].id])
    if wf.stages[0].roles[:1] == ["builder"]:
        reach.add("planned")  # the split parts of a builder land there
    for s in wf.stages:
        if s.id not in reach:
            errs.append(f"stage {s.id!r} is not reachable from the first stage {wf.stages[0].id!r}")
    # every cycle must pass a stage with max_loops > 0: without those stages the graph must be acyclic
    bounded = {s.id for s in wf.stages if s.max_loops > 0}
    state: dict[str, int] = {}

    def cyclic(node: str) -> bool:
        state[node] = 1
        for t in nxt.get(node, []):
            if t in bounded:
                continue
            if state.get(t) == 1 or (t not in state and cyclic(t)):
                return True
        state[node] = 2
        return False

    if any(s.id not in bounded and s.id not in state and cyclic(s.id) for s in wf.stages):
        errs.append("a loop has no stage with max_loops > 0 (it could repeat forever)")
    return errs
