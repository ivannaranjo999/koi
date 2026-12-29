"""The lines of `koi doctor` about the test results on the git host. Reads koi's state only, never the host.

Not a check: a warning would become a health alert and maybe a ticket, but failing tests have their own Needs you row,
and a missing key is only said here."""
from __future__ import annotations

from koi import ci, ci_results, gitremote, times
from koi.store import Store


def _missing(cfg, problem: dict) -> str:
    set_key = f"koi config set GITHUB_TOKEN -p {cfg.name}"
    if problem.get("key"):
        return ("koi cannot read them: the project's GITHUB_TOKEN has no right to. Give it `Actions: read` (and "
                f"`Checks: read` for the names of failed tests) for this repository, or a new one: `{set_key}`")
    return ("koi cannot read them: the repository is private and the project has no GITHUB_TOKEN. Set a fine-grained token "
            f"for this repository with `Actions: read`: `{set_key}`")


def doctor_lines(cfg) -> list[str]:
    try:
        if not ci.test_workflows(cfg.repo) or not gitremote.github_slug(cfg.repo, cfg.git.remote):
            return []
        state = ci_results.load(Store(cfg.db_path))
        problem, last = state["problem"] or {}, ci_results.last_results(state)
        if problem.get("kind") == "access":
            text = _missing(cfg, problem)
        elif problem:
            text = f"{problem['text']}, next try {times.token(state['next'])}" + (f"; last: {last}" if last else "")
        else:
            text = last or "no result yet: koi reads them after its next push"
        if state["open"]:
            text += f". The {ci_results.sentence(state)}. {ci_results.link(state)}".rstrip()
        return [f"Tests on {state['host']}: {times.localize(text)}"]
    except Exception as e:  # noqa: BLE001 - never raise from doctor
        return [f"Tests on the git host: could not be checked ({type(e).__name__})"]
