"""The things of this machine: the AI tool of new projects, the agent image, the login service, and upkeep and checks
koi runs without AI. They need the host: none of them works inside kAI's container."""
from __future__ import annotations

import argparse

from koi.things import output
from koi.things.table import Entry, Thing


def _set_tool(s: argparse.ArgumentParser) -> None:
    from koi import executors

    s.add_argument("names", nargs="?", metavar="NAMES",
                   help=f"{', '.join(executors.project_names())}; several with commas: the first is for new projects, all "
                        "get their login step (default: the saved choice, else asked in a terminal, else the one found here)")


def _run_image(s: argparse.ArgumentParser) -> None:
    s.add_argument("--for-project", action="store_true",
                   help="show the image with the language versions this project needs and the shared one lacks, and its "
                        "declared project tools, ask, build it and use it for this project only")
    s.add_argument("-y", "--yes", action="store_true", help="with --for-project: build without asking")
    s.add_argument("--tag", help="name of the image (default: the setting runner.image)")
    s.add_argument("--no-browser", action="store_true",
                   help="skip headless Chromium and the koi-shot helper (smaller image)")
    s.add_argument("--tools", metavar="LIST",
                   help="agent CLIs to install, comma-separated: claude, codex, copilot, gemini (default: the variable KOI_TOOLS, the "
                        "setting new_project_tool, what the projects need and what the image already has)")


def _run_ci_check(s: argparse.ArgumentParser) -> None:
    s.add_argument("--ref", default="HEAD", help="committed ref to check")
    s.add_argument("--repo", default=".", help="repository (default: current directory)")
    s.add_argument("--python", action="append", help="python version override, e.g. 3.12 (repeatable)")
    s.add_argument("--cpus", type=int, help=argparse.SUPPRESS)


def _create_service(s: argparse.ArgumentParser) -> None:
    s.add_argument("--no-start", action="store_true", help="enable for the next login, don't start now")


def _get_service(s: argparse.ArgumentParser) -> None:
    output.add_option(s, ("json", "yaml"))  # there is one: it has no ids


THINGS = (
    Thing("tool", "tool", "The AI tool of new projects, and how to log in", short=("tools",), verbs={
        "get": Entry("The saved choice and its login step.", "koi.commands.first_tool_cmd:get_tool", args=output.add_option,
                     in_kai=False, instead="koi get config new_project_tool", examples=("koi get tool", "koi get tool -o json")),
        "set": Entry("Choose the AI tool of new projects (setting new_project_tool) and show its login step. Without NAMES a "
                     "saved choice is only shown. Existing projects keep their tool.",
                     "koi.commands.first_tool_cmd:set_tool", args=_set_tool, in_kai=False,
                     instead="koi set config new_project_tool NAME", examples=("koi set tool codex", "koi set tool codex,claude")),
    }),
    Thing("image", "image", "The Docker image agents run in", verbs={
        "run": Entry("Build the agent image.", "koi.commands.maintenance:run_image", args=_run_image, in_kai=False,
                     examples=("koi run image", "koi run image --tools claude,codex", "koi run image --no-browser",
                               "koi -p demo run image --for-project")),
    }),
    Thing("brain", "brain", "Upkeep of the project's notes, without AI", verbs={
        "run": Entry("Split oversize notes into an index plus sub-notes, archive old Log/Decisions entries, correct the paths of "
                     "moved files, add unlisted files in the map notes and drop those rows once a note describes the file, "
                     "refresh the code skeleton (brain.skeleton) and list "
                     "what still needs a human. koi also does this on its own while paused and after merges.",
                     "koi.commands.reports:run_brain", in_kai=False, examples=("koi run brain", "koi run brain -p demo")),
    }),
    Thing("ci-check", "ci-check", "The repository's CI, replayed on this machine", verbs={
        "run": Entry("Replay the repo's CI locally: clean clone, scrubbed env, one run per runtime version "
                     "(exit 0 ok, 1 failed, 3 install failed, 4 runtime missing).",
                     "koi.commands.maintenance:run_ci_check", args=_run_ci_check, in_kai=False,
                     examples=("koi run ci-check", "koi run ci-check --ref main --python 3.12")),
    }),
    Thing("service", "service", "Starting koi at login (Linux, systemd)", verbs={
        "get": Entry("Whether koi starts at login and the service runs (exit 1 when it does not run).",
                     "koi.commands.daemon:get_service", args=_get_service, in_kai=False,
                     examples=("koi get service", "koi get service -o json")),
        "create": Entry("Start koi at login, and now. Run it again after PATH or the tools changed.",
                        "koi.commands.daemon:create_service", args=_create_service, in_kai=False,
                        examples=("koi create service", "koi create service --no-start")),
        "delete": Entry("Stop the login service and remove it. koi itself stays installed.", "koi.commands.daemon:delete_service",
                        in_kai=False, examples=("koi delete service",)),
    }),
)
