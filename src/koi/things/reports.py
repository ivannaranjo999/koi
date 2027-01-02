"""The things koi reports: usage, cost, models, the digest, releases, jobs and what waits for a person."""
from __future__ import annotations

import argparse

from koi.things import output
from koi.things.table import Entry, Thing

DATA = ("json", "yaml")  # a report is one object: it has no ids


def _get_usage(s: argparse.ArgumentParser) -> None:
    only = s.add_mutually_exclusive_group()
    only.add_argument("--full", action="store_true", help="also the raw /usage text")
    output.add_option(only, DATA)


def _cost(s: argparse.ArgumentParser) -> None:
    s.add_argument("period", nargs="?", choices=["today", "week", "month", "all"], default="all",
                   help="default: all, since the first run; today and month start at local midnight")
    s.add_argument("--overhead", action="store_true",
                   help="what several agents cost on top: per ticket and stage, split vs unsplit, parallel overlap")
    s.add_argument("-a", "--all", action="store_true", help="every row (default: the top 10)")
    output.add_option(s, DATA)


def _get_models(s: argparse.ArgumentParser) -> None:
    s.add_argument("role", nargs="?", metavar="ROLE", help="only this role (builder, reviewer, ...)")
    s.add_argument("-a", "--all", action="store_true",
                   help="every table (scores, effort, damage, escalations) with all rows")
    output.add_option(s, DATA)


def _get_digest(s: argparse.ArgumentParser) -> None:
    output.add_option(s, DATA)


def _limit(s: argparse.ArgumentParser, default: int) -> None:
    s.add_argument("-n", "--limit", type=int, default=default, metavar="N", help=f"how many decisions (default {default})")


def _get_release(s: argparse.ArgumentParser) -> None:
    _limit(s, 5)
    output.add_option(s, DATA)


def _describe_release(s: argparse.ArgumentParser) -> None:
    _limit(s, 10)


def _get_jobs(s: argparse.ArgumentParser) -> None:
    s.add_argument("name", nargs="?", metavar="NAME", help="only this one")
    output.add_option(s)


def _describe_job(s: argparse.ArgumentParser) -> None:
    s.add_argument("name", metavar="NAME", help="a name from koi get jobs")
    output.add_option(s, DATA)


def _run_job(s: argparse.ArgumentParser) -> None:
    s.add_argument("name", nargs="?", metavar="NAME", help="a name from koi get jobs")
    s.add_argument("-y", "--yes", action="store_true", help="deploy to a release environment without asking")


def _get_todo(s: argparse.ArgumentParser) -> None:
    s.add_argument("-v", "--verbose", action="store_true", help="why and how for each item")
    output.add_option(s)


def _todo_item(s: argparse.ArgumentParser) -> None:
    s.add_argument("id", metavar="TICKET", help="ticket id, or DATA, DEPLOY, PROJECT-TOOLS, RULES, TESTS or TOOLS")
    s.add_argument("action_id", nargs="?", metavar="ITEM",
                   help="item id such as A1, a gate G1, a deploy environment or a rule name")


def _create_release(s: argparse.ArgumentParser) -> None:
    s.add_argument("--version", dest="version", metavar="X.Y.Z", help="release this version instead of the computed one")


THINGS = (
    Thing("todo", "todo", "What waits for you: questions, approvals, actions", verbs={
        "get": Entry("What waits for you, what holds up work first, each with the command that deals with it.",
                     "koi.commands.todo_cmd:get_todo", args=_get_todo,
                     examples=("koi get todo", "koi get todo -v", "koi get todo -o json")),
        "describe": Entry("One item in full: an action (T-3 A1), an approval gate (T-3 G1), data for agents (DATA A1), a "
                          "failed fetch (DATA F-NAME), a failed deploy (DEPLOY dev), a proposed house rule (RULES NAME), "
                          "project tools to build (PROJECT-TOOLS), "
                          "failing tests on the git host (TESTS host) or a failed tool update (TOOLS update).",
                          "koi.commands.todo_cmd:describe_todo", args=_todo_item,
                          examples=("koi describe todo T-3 A1",)),
        "delete": Entry("Take one item off the list without doing it: an action you did or do not want (T-3 A1; no setting is "
                        "written), data (DATA A1, never asked again), a failed fetch, deploy or tool update, failing tests, "
                        "project tools (PROJECT-TOOLS ID, asked again when the steps change), or a proposed house rule (RULES NAME, never asked again).",
                        "koi.commands.todo_cmd:delete_todo", args=_todo_item,
                        examples=("koi delete todo T-3 A1", "koi delete todo DEPLOY dev")),
    }),
    Thing("usage", "usage", "Your Claude usage, and how many agents it allows", verbs={
        "get": Entry("Your Claude subscription usage (free).", "koi.commands.reports:get_usage", args=_get_usage,
                     examples=("koi get usage", "koi get usage --full")),
        "describe": Entry("How many agents koi runs now and why, with the settings that change it.",
                          "koi.commands.reports:describe_usage", examples=("koi describe usage",)),
    }),
    Thing("cost", "cost", "What the team spent", verbs={
        "get": Entry("Spend per role, per ticket and the 5 most expensive runs; with --overhead what several agents "
                     "cost on top (free).", "koi.commands.reports:get_cost", args=_cost,
                     examples=("koi get cost", "koi get cost week -a", "koi get cost --overhead",
                               "koi get cost today -o json")),
    }),
    Thing("model", "models", "Which model koi picks per role, and why", verbs={
        "get": Entry("What koi would pick now per role, and the learned scores behind it (free).",
                     "koi.commands.reports:get_models", args=_get_models,
                     examples=("koi get models", "koi get models reviewer -a", "koi get models -o json")),
    }),
    Thing("digest", "digest", "What happened and what comes next", verbs={
        "get": Entry("What happened since the last digest and what comes next (free).", "koi.commands.reports:get_digest",
                     args=_get_digest, examples=("koi get digest",)),
        "run": Entry("Print the digest and start the next one from now.", "koi.commands.reports:run_digest",
                     examples=("koi run digest",)),
    }),
    Thing("release", "release", "What waits for a release, and what was decided", short=("releases",), cannot={
        "delete": "a release cannot be deleted: its tag and its commit are public; fix what is wrong and run koi create release"}, verbs={
        "get": Entry("What waits for a release, the last release and the latest decisions.", "koi.commands.reports:get_release",
                     args=_get_release, examples=("koi get release", "koi get release -n 1 -o yaml")),
        "describe": Entry("The release decisions with their exact input.", "koi.commands.reports:describe_release",
                          args=_describe_release, examples=("koi describe release -n 3",)),
        "create": Entry("Release the work branch now: merge release-branch hotfixes back, bump the version (from CHANGELOG.md "
                        "## Unreleased, or the ticket titles when there is no CHANGELOG.md, unless --version), roll the "
                        "changelog, commit `Release vX.Y.Z`, verify, fast-forward the release branch, tag and push. Never forces.",
                        "koi.commands.reports:create_release", args=_create_release, in_kai=False,
                        examples=("koi create release", "koi create release --version 1.4.0")),
    }),
    Thing("job", "jobs", "Routines, deploys and data fetches", verbs={
        "get": Entry("Every job with its state, last and next run. Deploys are named deploy-ENV, fetches of data.remote "
                     "data-NAME.", "koi.commands.job_cmd:get_jobs", args=_get_jobs,
                     examples=("koi get jobs", "koi get job selfcheck", "koi get jobs -o json")),
        "describe": Entry("One job: what it does, its schedule, its last result and its history.",
                          "koi.commands.job_cmd:describe_job", args=_describe_job,
                          examples=("koi describe job selfcheck", "koi describe job selfcheck -o json")),
        "run": Entry("Run one now, ignoring its schedule. A deploy (deploy-ENV) or a fetch (data-NAME) is queued for the running "
                     "koi. Only architecture_review leads to an AI run: it files its ticket now.",
                     "koi.commands.job_cmd:run_job", args=_run_job, in_kai=False, instead="koi get jobs shows the last results",
                     examples=("koi run job selfcheck", "koi run job deploy-prod -y", "koi run job data-stats -p demo")),
    }),
)
