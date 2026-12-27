"""Stage lists the tests share."""

from koi.workflow import Workflow, parse_workflow


def old_stages() -> list[dict]:
    """A planner, a programmer, a reviewer and a tester in turn, as a project file has them."""
    return [
        {"id": "backlog", "title": "Ideas", "roles": ["planner"]},
        {"id": "planned", "title": "Ready", "kind": "automatic"},
        {"id": "in_progress", "title": "Building", "roles": ["programmer"]},
        {"id": "review", "title": "Review", "roles": ["reviewer"], "on_fail": "in_progress"},
        {"id": "testing", "title": "Testing", "roles": ["tester"], "on_fail": "in_progress"},
        {"id": "ready_to_merge", "title": "Merging", "kind": "human", "on_fail": "in_progress"},
        {"id": "done", "title": "Done", "kind": "automatic"},
    ]


def old_roles() -> Workflow:
    """`old_stages` as a workflow: what most engine tests drive."""
    wf = parse_workflow(old_stages())
    wf.name = "standard"
    return wf


def short() -> list[dict]:
    """A planner and a programmer, no review, as a project file has them."""
    return [{"id": "backlog", "roles": ["planner"], "on_pass": "in_progress"},
            {"id": "in_progress", "roles": ["programmer"], "on_pass": "done"},
            {"id": "done", "kind": "automatic"}]
