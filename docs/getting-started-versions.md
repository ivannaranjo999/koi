---
title: The project's own image
description: Old language versions and extra tools in an agent image for one project.
group: howto
---

# The project's own image

`koi init` and `koi doctor` read which versions of Java, Python, PHP, Node, Ruby and Go your project needs, without AI. They say which ones the agent image lacks, for example `needs Java 6 (pom.xml) and Python 2.7 (.travis.yml); the agent image has neither`.

## Where versions are read from

| Trust, highest first | Files at the top of the repository |
|---|---|
| version files | `.python-version`, `.ruby-version`, `.nvmrc`, `.java-version`, `.tool-versions` |
| CI | GitHub workflows, `.gitlab-ci.yml`, `.travis.yml` |
| Dockerfile | `FROM` lines of official images |
| build files | `pom.xml`, `build.gradle`, `composer.json`, `package.json`, `setup.py`, `setup.cfg`, `pyproject.toml`, `tox.ini`, `Gemfile`, `go.mod` |

- The most trusted files that name a language decide; another answer is named too.
- A version in use must be in the image. Of a list of supported versions one is enough; for `>=5.3` any allowed version.
- A Java level needs a JDK that can still compile for it (17 cannot build Java 6). With `uv`, Python 3.7 and newer count as there.
- Without Docker or the image, and with the local runner, the sentence ends in `not checked`.

## Build it

```
koi run image --for-project          # outside the repository: add -p NAME
```

It shows the versions, the declared project tools, the downloads and the whole Dockerfile, and builds only after your yes (`--yes` in a script). Then it sets `runner.image` to `koi-agent-<project>:latest` for this project only. If the build fails or a version does not answer, nothing changes. kAI has no Docker: you run this yourself.

| Language | Versions koi can add |
|---|---|
| Java | 6, 7 (only x86-64), 8, 11, 17 |
| Python | 2.7 (3.7 and newer come from `uv`; not 3.6) |
| PHP | 5.6, 7.4 |
| Node | 14, 16, 18 |

- Each is a fixed release with its SHA-256, from the project's site over HTTPS. For other versions set your own `runner.image`, or add them to the file.
- The oldest is the plain command (`java`, `php`, `python`); each also has its own name: `java6`, `php5.6`, `python2.7`, `node14`. `python3` and `node` stay the image's own.
- Old versions get no security updates. They are only in this project's image.

**The file** is `~/.koi/projects/<n>/agent-image/Dockerfile`, never in your repository. Edit it to add more and run the command again; koi keeps your edits. Keep its `koi.toolchains` and `koi.project-tools` lines. Delete the file to get koi's version back.

**Rebuilds:** when the shared image changes, koi builds this one again from the same file. If that fails, the old one stays.

**Reminder:** while versions are missing, Needs you has one row `IMAGE`. `koi delete todo IMAGE versions` takes it off until other versions are missing.

## Project tools

The image also gets the [tools the project declares](project-tools.md). You can say yes to them in Needs you (row `PROJECT-TOOLS`) too, and kAI [proposes them at setup](kai.md#your-projects-own-tools).

- Every install line and check is shown first. The lines run as root and can download anything: say yes only when you know what they do. The yes counts for exactly these lines.
- For [tools that are not public](project-tools.md#tools-that-are-not-public) you also see the files and the names of the secrets, never a value. A changed file needs a new yes.
- If a tool's check fails in the new image, the old image stays.
- Rebuilds use the file you said yes to: after you change a tool, run the command again.
- When nothing is left to add, koi prints the command that goes back to the shared image.
- koi never changes a file you edited or your own `runner.image`; it prints the lines to add.
- With the local runner, install the tools on your machine.
