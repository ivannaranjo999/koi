"""Stage lists the tests share."""

from koi.workflow import Workflow, parse_workflow


def planner_stages() -> list[dict]:
    """A planner of the project's own, the builder and a reviewer in turn, as a project file has them."""
    return [
        {"id": "backlog", "title": "Ideas", "roles": ["planner"]},
        {"id": "planned", "title": "Ready", "kind": "automatic"},
        {"id": "in_progress", "title": "Building", "roles": ["builder"]},
        {"id": "review", "title": "Review", "roles": ["reviewer"], "on_fail": "in_progress"},
        {"id": "ready_to_merge", "title": "Merging", "kind": "human", "on_fail": "in_progress"},
        {"id": "done", "title": "Done", "kind": "automatic"},
    ]


def planner_roles() -> Workflow:
    """`planner_stages` as a workflow."""
    return parse_workflow(planner_stages())


def own_planner(cfg) -> None:
    """`planner_roles` in a project that has the planner's role file: koi ships no such role, so a run of it needs one."""
    write_planner(cfg.roles_dir)
    cfg.workflow = planner_roles()


def write_planner(folder) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "planner.md").write_text("# Role: planner\nWrite the plan into handoff.md. Do not write code.\n")


def short() -> list[dict]:
    """A builder and a uiux stage, no review, as a project file has them."""
    return [{"id": "backlog", "roles": ["builder"], "on_pass": "in_progress"},
            {"id": "in_progress", "roles": ["uiux"], "on_pass": "done"},
            {"id": "done", "kind": "automatic"}]
