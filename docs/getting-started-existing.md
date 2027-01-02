---
title: Existing projects
description: How koi treats a repository that already has code and history.
group: start
---

# An existing project

A repository is an existing project when it has code and at least 20 commits, or a first commit at least 30 days old (a shallow clone counts too). koi's own source and projects koi started from an idea never are.

Setup then prints two lines, each with how to change it:

```
existing project: small changes only
branches from trunk, opens pull requests, you release
```

With a remote that is not on GitHub, or no remote, the second line says `leaves finished branches for you to merge` and names your own branch.

## What stays yours

- **Your repository.** Setup commits nothing, writes no file and makes no branch, also with uncommitted work in it. Only an empty repository without commits gets a first commit. Files never committed are yours to commit first.
- **Your branches.** koi makes no `koi/dev`. Tickets start from your branch and go back to it. `--branch NAME` picks it.
- **Merging and releases.** koi writes `git.auto_merge: false` (unless you pass `--auto-merge` or say yes) and `git.release: manual`. `koi create release` works when you want it.

## Which branch

| Situation | Tickets start from |
|---|---|
| a remote | its default branch as your clone knows it, else `main`, `master` or the checked out one |
| no remote | the checked out branch |
| a `dev` or `develop` branch still in use | that branch |

The branch is written as `git.work_branch` and `git.release_branch`.

## How a ticket ends

| Remote | Result |
|---|---|
| GitHub, with a `GITHUB_TOKEN` | a pull request |
| GitHub, without the token | a link that opens one |
| other, or none | a branch and the merge command |

See [when you merge yourself](merging.md#when-you-merge-yourself).

## How agents behave

- **Small changes only.** The smallest change that solves the ticket, with the same line endings, encoding, language level and libraries. A changelog line and docs only where you have them, a test where there is a place for one, else the output before and after. See [roles](roles.md#existing-projects).
- **No work of its own.** koi writes `code.small_changes: true`, `auto_ideas.enabled: false` and `architecture_review.enabled: false`. kAI is told not to propose to modernise your code.
- **Old files keep their format.** A run that rewrites line endings or encoding of a whole file goes back before review ([old code](workflow.md#how-koi-works-on-its-own)).
- **Tests that already fail do not block.** Only new failures stop a merge, hotfix or release ([how](merging.md#tests-that-already-fail)).

## Change it

- `--changes small` or `--changes normal` (`koi init`, `koi create project --repo PATH`) overrules the guess, branches and releases too.
- Later: `koi set config code.small_changes --default`, and the same for `auto_ideas.enabled` and `architecture_review.enabled`. Branches, merging and releases are the `git:` part of `koi edit config`.
- `koi get project NAME` shows `small` or `normal` under CHANGES.
- koi looks only during setup: older projects keep their settings.
