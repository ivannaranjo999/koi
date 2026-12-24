"""Ticket dependency graph and critical path. Pure functions, no I/O."""
from __future__ import annotations

from koi.board import CLOSED

WEIGHTS = {"small": 1, "medium": 2, "large": 4}
DEFAULT_WEIGHT = 2


def _num(tid: str) -> tuple:
    tail = str(tid).rsplit("-", 1)[-1]
    return (0, int(tail), str(tid)) if tail.isdigit() else (1, 0, str(tid))


def _cycles(deps: dict[str, list[str]]) -> list[list[str]]:
    """Strongly connected components with more than one node (or a self-loop), Tarjan."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on: set[str] = set()
    out: list[list[str]] = []
    counter = [0]

    def visit(v: str) -> None:
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on.add(v)
        for w in deps[v]:
            if w not in index:
                visit(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop()
                on.discard(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1 or v in deps[v]:
                out.append(sorted(comp, key=_num))

    for v in sorted(deps, key=_num):
        if v not in index:
            visit(v)
    return out


def analyze(tickets: list[dict]) -> dict:
    by_id = {t["id"]: t for t in tickets}
    deps = {i: [d for d in dict.fromkeys(t.get("depends_on") or []) if d in by_id] for i, t in by_id.items()}
    missing = {i: [d for d in dict.fromkeys(t.get("depends_on") or []) if d not in by_id] for i, t in by_id.items()}
    cycles = _cycles(deps)
    bad = {i for c in cycles for i in c}

    def weight(t: dict) -> int:
        return 0 if t.get("status") in CLOSED else WEIGHTS.get(t.get("complexity"), DEFAULT_WEIGHT)

    level: dict[str, int] = {}
    finish: dict[str, int] = {}
    best_dep: dict[str, str | None] = {}

    def calc(i: str) -> bool:
        """Compute level/finish; False if i is cyclic or depends on a cyclic node."""
        if i in level:
            return True
        if i in bad:
            return False
        ok = True
        for d in deps[i]:
            ok = calc(d) and ok
        if not ok:
            bad.add(i)
            return False
        ds = deps[i]
        level[i] = 1 + max(level[d] for d in ds) if ds else 0
        pick = max(ds, key=lambda d: (finish[d], -_num(d)[1])) if ds else None
        best_dep[i] = pick
        finish[i] = weight(by_id[i]) + (finish[pick] if pick else 0)
        return True

    for i in sorted(by_id, key=_num):
        calc(i)

    open_ok = [i for i in by_id if i in level and by_id[i].get("status") not in CLOSED]
    path: list[str] = []
    if open_ok:
        end = max(open_ok, key=lambda i: (finish[i], -_num(i)[1]))
        cur: str | None = end
        while cur is not None:
            if by_id[cur].get("status") not in CLOSED:
                path.append(cur)
            cur = best_dep[cur]
        path.reverse()
    crit_set = set(path)
    crit_total = finish[path[-1]] if path else 0

    # latest finish allowed without delaying the project -> slack
    latest: dict[str, int] = {i: crit_total for i in open_ok}
    for i in sorted(open_ok, key=lambda i: -level[i]):
        for d in deps[i]:
            if d in latest:
                latest[d] = min(latest[d], latest[i] - weight(by_id[i]))
    nodes = []
    for i in sorted(by_id, key=_num):
        t = by_id[i]
        nodes.append({
            "id": i, "title": t.get("title"), "status": t.get("status"), "complexity": t.get("complexity"),
            "weight": weight(t), "depends_on": deps[i], "missing": missing[i],
            "blocked_by": [d for d in deps[i] if by_id[d].get("status") != "done"],
            "level": level.get(i), "finish": finish.get(i),
            "slack": (latest[i] - finish[i]) if i in latest else None,
            "on_critical": i in crit_set, "cyclic": i in bad,
        })
    return {"nodes": nodes, "critical_path": path, "cycles": cycles,
            "total_effort": sum(weight(t) for t in tickets), "critical_effort": sum(weight(by_id[i]) for i in path)}
