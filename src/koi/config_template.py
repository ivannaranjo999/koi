"""The yaml text a new project's config file starts from: only what a new project chooses."""

from __future__ import annotations

TEMPLATE = """\
# koi project settings. Only what this project chooses is here; everything else has a default.
# All settings: koi get config -a (what they mean: docs/settings.md). Change one: koi set config KEY VALUE
# Secrets never go here: shared ones in ../secrets.env, this project's own ones in {name}.env next to this file.
project:
  name: {name}
  repo: {repo}

tool: claude                 # the agent tool that runs the roles (claude = Claude Code)

billing:
  mode: {billing}            # subscription (your own Claude plan) | api (ANTHROPIC_API_KEY)

runner:
  kind: {runner}             # docker (isolated, recommended) | local (runs on this machine, less isolated)

git:
  work_branch: {work_branch}          # agents branch from here and auto-merge lands here
  release_branch: {release_branch}       # where releases live (same as work_branch: single-branch)
  auto_merge: {auto_merge}          # merge by itself after review + tests (false: you merge)

commands:
  verify: {verify}   # test command run on the merged code before pushing; null = skip

limits:
  max_same_file: 1          # tickets that may work on the same file at once
"""
