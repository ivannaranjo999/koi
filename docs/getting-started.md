# Getting started and upkeep

Setup details after the [quick start](../README.md#quick-start): the first run per AI tool, the agent image, `koi init`, updating and uninstalling.

## First run: Claude, Codex, Copilot, Gemini or your own model

You need one of the five. Only the first rows differ:

| | Claude | Codex | GitHub Copilot | Google Gemini | Your own model (`local-ai`) |
|---|---|---|---|---|---|
| Install koi for it | `install.sh --tool claude` | `install.sh --tool codex` | `install.sh --tool copilot` | `install.sh --tool gemini` | `install.sh --tool local-ai` |
| Before the first run | `claude setup-token`, then paste the token after `CLAUDE_CODE_OAUTH_TOKEN=` in `~/.koi/config/secrets.env` | `codex login`, or `OPENAI_API_KEY=...` in `~/.koi/config/secrets.env` | a fine-grained GitHub token with the permission "Copilot Requests": `COPILOT_GITHUB_TOKEN=...` in `~/.koi/config/secrets.env` | `GEMINI_API_KEY=...` in `~/.koi/config/secrets.env`, or run `gemini` once and choose Login with Google | a running server with a model, e.g. `ollama pull qwen2.5-coder:14b` ([local AI](local-ai.md)) |
| In your repository | `koi init --tool claude` | `koi init --tool codex` | `koi init --tool copilot` | `koi init --tool gemini` | `koi init --tool local-ai --local-model qwen2.5-coder:14b` |
| CLI for `--runner local` | Claude Code | Codex CLI | Copilot CLI (`npm install -g @github/copilot`) | Gemini CLI (`npm install -g @google/gemini-cli`) | Codex CLI (it drives your model) |
| What koi reads your limits from | `/usage` of your subscription | none; optional `tool_limits` ([executors](executors.md)) | none; optional `tool_limits` ([executors](executors.md#copilot-specifics)) | none; optional `tool_limits` ([executors](executors.md#gemini-specifics)) | none, it costs nothing per run |
| `koi init` opens kAI | yes (in Docker) | only with a Claude login | only with a Claude login | only with a Claude login | only with a Claude login |

With `curl`, the option goes after `sh -s --`: `curl -fsSL .../install.sh | sh -s -- --tool codex`. The rest is the same for all five:

```sh
koi doctor                       # no check should fail
koi idea "what you want built"
koi up -d                        # the dashboard: http://localhost:7777
```

**kAI needs Claude.** The setup chat (of `koi init` or a new project in the dashboard) and `koi chat` run on Claude only. Without a Claude login `koi init` asks [short questions](#koi-init) instead and never asks for one; the agents, and the dashboard do not need it.

## The agent image

The agent image includes headless Chromium and `koi-shot`, so agents can check a UI they serve inside their container: `koi-shot http://localhost:8000 --size 390x844 --locale es-ES --click "#menu" --wait-for ".ready" --out out/shots/home.png` (add `--text` to print the visible text; `--scale` defaults to 0.5). Screenshots show CSS transitions and one-time animations already finished, so a panel opened with `--click` appears in its final place; what happens on the way is on a [film strip](#film-strips-and-states). Only `localhost`, `127.0.0.1`, `[::1]` and `file://` URLs are allowed. The builder and uiux roles use it to check UI changes at desktop and phone widths and save the PNGs under `out/shots/`. `koi run image --no-browser` leaves it out (smaller image); `koi doctor` warns when the image has no browser. With the docker runner `koi doctor` also starts a throwaway container (`container start`, required; a broken Docker networking after a kernel update shows here with a hint) and, on Linux, warns when the running kernel has no modules in `/lib/modules` (`kernel modules`: reboot). A failed `docker run` is classified without AI (`src/koi/runner_health.py`): infrastructure problems raise `InfraError` instead of failing the ticket's run as its own fault. The image carries `koi.code` and `koi.browser` labels; `koi doctor`, `koi status` and the dashboard warn when it is older than the code or has no `koi.browser` label (run `koi run image`). An image without that label (built before it existed) is not taken to have no browser: koi runs `koi-shot` in it once to find out (cached per image id; if docker gives no answer, the image is kept and the probe retried after 5 minutes). The check is cached for 60 s and silent without Docker. With the docker runner, the idle job `image_rebuild` (see `koi get jobs`) rebuilds a stale image, or one without the `koi.browser` label, on its own, keeping its browser choice: it builds `<tag>-new`, then retags, so the old image works until the build succeeds; a failed build is logged and retried after the job gap. builder and uiux runs wait while such a rebuild is due; other roles proceed. The image installs only the agent CLIs you pick: `koi run image --tools claude,codex` (build arg `KOI_TOOLS`; default: Claude Code only). `koi update` rebuilds with the same tools. A `runner.image` you built yourself is used as is and never rebuilt.

### Film strips and states

A still picture misses what a page shows during a click, a hover or an animation. Two options of `koi-shot` make one PNG of it:

- `koi-shot URL --strip click:#save`: 8 frames over one second, one before the press, then pressed (up to 300 ms) and released, each with its time in ms. Also `hover:SELECTOR`, `focus:SELECTOR` (as the keyboard does it), `scroll` or `scroll:SELECTOR`, and `none` or `none:SELECTOR` for an animation that runs by itself. `--click` still works and runs before the strip, for example to open a menu.
- `koi-shot URL --states "#save"`: the element normal, hovered, focused and pressed side by side. A change that comes and goes within the state (a shadow for 150 ms) gets a picture of its own, `only briefly`.

`--frames` (2 to 24) and `--ms` (50 to 10000) set the number of frames and the length. `--area SELECTOR` or `--area page` shows more than the element with 24 px around it. The picture is at most about 1200x900 px. `=` in a label means nothing changed since the frame before (in states: since `normal`), so `hovered = normal` shows a missing hover style.

The times are measured: Chromium reports when it painted each frame, and the picture is within 35 ms of its time. Effects drawn by a script (canvas, `setTimeout`) are right too. Chromium paints every 17 ms; when the frames of a strip are closer than that, or with `--slow N`, CSS animations run slower and the times are those of the animation. Script effects do not slow down, and the strip says so; a page with a canvas or video is slowed only with `--slow`.

Coding runs of tickets that change a user interface are asked for both pictures of the controls and animations they changed ([roles](roles.md#design-guide)). Saved in `out/shots/`, they are part of the ticket's proof.

### The AI tool of this machine

`install.sh` runs `koi set tool` before it builds the agent image. It looks for `claude`, `codex`, `copilot` and `gemini` on PATH and for a `local-ai` server, asks once which one new projects use, saves the answer as the setting `new_project_tool` and prints the login step. It never asks for a token or key.

| Situation | What happens |
|---|---|
| `KOI_TOOLS=codex,claude` or `--tool codex,claude` (the option wins) | no question; the first is saved, all go into the agent image |
| a terminal, also with `curl ... \| sh` | one question; Enter takes the tool found here |
| no terminal | the tool found here (claude first); when none is found, claude, and nothing is saved |
| a choice is already saved, or the machine has projects | no question, nothing changes |

An unknown tool name gives a warning and the install goes on. When `KOI_VERSION` names a release older than the installer, which does not know its commands, the installer says so, skips the AI tool and the agent image, and names the `install.sh` of that release. It also creates `~/.koi/config/secrets.env` (mode 600, no values), the file the login step names. Run `koi get tool` at any time to see the login step again, and `koi set tool NAME` to change the choice. Existing projects keep their tool, and the agent image never loses one.

### From the dashboard

With no projects yet, the Pond asks "What do you want to build?". One answer creates the project in your projects folder, files the idea and opens kAI's [setup chat](kai.md#a-new-project-from-the-dashboard). Without Docker or a Claude login the project and the idea are created all the same.

### `koi init`

`koi init` in a terminal asks which [AI tool](executors.md) the project uses, registers the project with what koi detects and then opens [kAI](kai.md#setup-mode-koi-init) in a new chat about that repository. kAI reads the repository, asks only what koi could not detect, shows the changes it proposes and makes them after your yes. Nothing merges by itself unless you pass `--auto-merge` or say so in the chat. It asks for a project name only when the folder's name cannot be used or is taken.

| Situation | What `koi init` does |
|---|---|
| empty repository, also one without commits | works; kAI asks what the project is and proposes a stack, settings and a first "project skeleton" ticket |
| repository with code and a history | sets it up as [an existing project](#an-existing-project): small changes only |
| files but no commit yet | works, commits nothing and says that you must commit them first |
| empty folder without git | offers to run `git init` |
| folder with files but without git | stops and prints the `git init` command |
| `--yes`, `--no-input` or no terminal | detected defaults and your flags, no questions, no AI |
| kAI cannot start (no Docker, or API mode without a key) | says why and asks the short questions below |
| the project uses another tool than claude | kAI runs on Claude, so koi opens it only when a Claude token or API key is already set; otherwise it asks the short questions below and never asks for a Claude login |
| kAI fails after the project was registered | the project stays; prints NEXT STEPS, and `koi chat` opens kAI later |
| the repository is already a project | points to `koi chat` |

The short questions, with the default in brackets (Enter accepts it):

```
AI tool for this project: claude, codex, copilot, gemini, local-ai (found here: codex) [codex]:
Project name [your-project]:
Merge by itself after review and tests? (y/N):
Test command to verify merges (empty = none) [python3 -m pytest -q]:
Release branch (work happens on a separate dev branch) [main]:
Runner: docker (isolated) or local [docker]:
```

**The AI tool.** The default is the setting `new_project_tool` when you set it (`koi set config new_project_tool codex`), else `claude` when its CLI is on PATH, else the first other tool found (`codex`, `copilot` or `gemini` on PATH, or `local-ai` when a server answers at its address), else `claude`. `--tool NAME` skips the question; with `--yes` or without a terminal koi takes the default. `local-ai` also needs a model: koi suggests the ones your server lists, or pass `--local-model` (and `--local-url` for another address, see [local AI](local-ai.md)). Without a terminal a missing model is an error and nothing is created. The answer is saved as `tool:` (and `local:`) in the project's yaml; change it later with `koi set config tool NAME`. `new_project_tool` never changes existing projects.

#### Language versions the project needs

`koi init` and `koi doctor` read, without AI, which versions of Java, Python, PHP, Node, Ruby and Go the project needs, say where they read them, and say which ones the agent image does not have, for example `needs Java 6 (pom.xml) and Python 2.7 (.travis.yml); the agent image has neither`. kAI gets the same sentence. Nothing is said when the image has what is needed. When it lacks some, koi can [build an image that has them](#an-agent-image-with-the-projects-versions).

| Trust, highest first | Files, at the top of the repository |
|---|---|
| version files | `.python-version`, `.ruby-version`, `.nvmrc`, `.java-version`, `.tool-versions` |
| CI | GitHub workflows (`setup-*` steps and matrix), `.gitlab-ci.yml` images, `.travis.yml` |
| Dockerfile | `FROM` lines of official images |
| build files | `pom.xml` and `build.gradle` (source/target level), `composer.json` `require.php`, `package.json` `engines`, `setup.py` (classifiers, `python_requires`), `setup.cfg`, `pyproject.toml` `requires-python`, `tox.ini`, `Gemfile`, `go.mod` |

The most trusted files that name a language decide; a lower one that says something else is named too (`Python 2.7 (.python-version; setup.py says >=3.8)`). A version in use (`2.7`, or each one of a CI matrix or a tox envlist) must be in the image; of a list of supported or allowed versions (`setup.py` classifiers, several lines in `.python-version`, several on a line of `.tool-versions`) one is enough; a constraint (`>=5.3`) is met by any version it allows. A Java level is met by a JDK that can still compile for it (JDK 17 cannot build Java 6). With `uv` in the image, Python 3.7 and newer count as there. The image is asked once, in a container without network. Without Docker or the image, and with the local runner, the sentence ends in `not checked`. Files over 256 KB and files koi cannot read are skipped.

#### An agent image with the project's versions

`koi run image --for-project` (with `-p NAME` outside the repository) shows the image koi would build for this project: the versions, the declared project tools, where the versions are downloaded, and the whole Dockerfile. It builds only after your yes (`--yes` in a script), and then sets `runner.image` to `koi-agent-<project>:latest` for this project. Other projects keep the shared image. When the image in use was already built from this file on the current shared image, there is nothing to build. A build that fails, or an image in which a version does not answer, changes neither the setting nor the image in use. kAI can explain the proposal but has no Docker: you run the command on your computer.

| Language | Versions koi can add |
|---|---|
| Java | 6, 7 (Azul Zulu, only on x86-64), 8, 11, 17 (Eclipse Temurin) |
| Python | 2.7 (compiled from python.org; 3.7 and newer come from `uv`; not 3.6: it crashes when built with the image's compiler) |
| PHP | 5.6, 7.4 (compiled from php.net, with curl, mbstring, mysqli, PDO for MySQL and SQLite, openssl, sockets, zip) |
| Node | 14, 16, 18 (nodejs.org) |

- **Exact and checked:** each version is a fixed release with its SHA-256, from the project's own site over HTTPS. For any other version koi says that it has no recipe and does not guess: set `runner.image` to an image of your own (`koi set config runner.image NAME`), or add the version to the file.
- **Names:** the oldest version is the plain command (`java`, `php`, `python`; `JAVA_HOME` too), and each one has its own name: `java6`, `javac6`, `java8`, `php5.6`, `python2.7`. `python3` stays the image's own. `node` always stays the one the agent tools run on; use `node14`, `npm14`, `npx14`. In a project with `code.small_changes` agents are told these names.
- **The file** is `~/.koi/projects/<n>/agent-image/Dockerfile`, never in your repository. Edit it to add more (Maven, Composer, PHP extensions) and run the command again: koi keeps an edited file as it is. Keep its `koi.toolchains` line: agents and the check after a build use it. Delete the file to get koi's version back.
- **Rebuilds:** the image is built on the shared agent image. When that changes (`koi run image`, `koi update`, new agent tools, a new base), koi builds the project's image again from its own file; if that fails, the old one stays. Compiling takes some minutes.
- **Reminder:** once a day koi compares (job `image_need`). While versions are missing, Needs you has one row `IMAGE`; `koi delete todo IMAGE versions` takes it off until other versions are missing.
- These old versions get no security updates any more. They are only in the image agents of this project run in.

**Project tools.** The image also gets the [tools the project declares](project-tools.md), after the language versions; a project that needs no old version can have an image with only tools. You can also say yes to them in Needs you (row `PROJECT-TOOLS`), and the running koi builds the image. At setup, kAI proposes the tools the repository needs and asks first ([kAI setup](kai.md#your-projects-own-tools)).

- koi shows every install line and check before it asks. The lines run as root while the image is built and can download anything: say yes only when you know what they do. Your yes (or `--yes`) counts for exactly these lines; koi keeps a hash of them in the project's database.
- Tools built from [your own files or with a secret](project-tools.md#tools-that-are-not-public): koi also shows the files (with size and hash) and the names of the secrets, never a value. A changed file needs a new yes.
- After the build koi runs each tool's check in the new image. If one fails, the old image and file stay.
- The tools are in the image, so runs do not install them again. Automatic rebuilds use the file you said yes to: a tool you declared, changed or deleted since then needs the command again.
- When nothing is left to add, koi builds nothing and prints the command that goes back to the shared image. Until you run it, the old image stays in use with the tools in it.
- koi does not change a file you edited or an image of your own (`runner.image`): it prints the lines to add by hand. In an edited file, keep the `koi.project-tools` line: it holds the checks.

With the local runner koi only says what is missing, and names the declared tools with their checks: install them on the machine.

#### An existing project

A repository is an existing project when it has code and at least 20 commits, or a first commit at least 30 days old (a shallow clone counts too). koi's own source and projects koi started from an idea never are. Setup then prints two lines, each with how to change it:

```
existing project: small changes only
branches from trunk, opens pull requests, you release
```

The second line follows the repository: `opens pull requests` is for a remote on GitHub (also without a `GITHUB_TOKEN`, see below). With any other remote or none it says `leaves finished branches for you to merge`, and the branch is the project's own (for example `branches from master`).

- **Your repository stays as it is.** Setup commits nothing, writes no file and makes no branch in a repository that has commits or files, also with uncommitted work in it. Only an empty repository without commits gets a first commit, because agents need one to start from. Files that were never committed are yours to commit first; koi says so.
- **Your branches stay as they are.** koi makes no `koi/dev`. Tickets start from the project's own branch and go back to it: the default branch of `origin` as your clone knows it, else `main`, `master` or the branch you have checked out. Without a remote it is the branch you have checked out. A `dev` or `develop` branch that is still in use (on the remote if there is one, with all work of the default branch or a commit that is not older) is where tickets start from instead. The short questions ask for this branch, and `--branch NAME` sets it. It is written as `git.work_branch` and `git.release_branch`.
- **You merge and you release.** koi writes `git.auto_merge: false` (unless you pass `--auto-merge` or say yes) and `git.release: manual`. A finished ticket ends as a pull request when the remote is on GitHub and the project has a `GITHUB_TOKEN`, as a link that opens one without the token, and as a branch with the merge command when there is no page for it ([how it ends](merging.md#when-you-merge-yourself)). `koi create release` works when you want it.
- **koi looks for no work of its own.** It writes `code.small_changes: true`, `auto_ideas.enabled: false` and `architecture_review.enabled: false` into the project's yaml. kAI is told not to propose to modernise the code.
- **Agents follow the project's own ways.** Every run of builder, uiux, reviewer and the conflict resolver gets a section "Existing project: small changes only" in its prompt: the smallest change that solves the ticket, the same line endings, encoding, language level and libraries, a changelog line and docs only where the project has them (none is created), and a test where there is a place for one, else the output before and after as proof. What an agent notices beside the ticket goes into its handoff, and runs are not asked for follow-up ideas ([how](roles.md#existing-projects)).
- **Old files keep their format.** A run that rewrites the line endings or the encoding of a whole file goes back before review, and long old files get no size note ([old code](workflow.md#how-koi-works-on-its-own)).
- **Tests that already fail do not hold up a merge, a hotfix or a release.** Only new failures do. Agents are told which tests failed before, and a test sweep files no ticket for them ([how koi tells them apart](merging.md#tests-that-already-fail)).

`--changes small` or `--changes normal` (`koi init`, `koi create project --repo PATH`) overrules the guess for all these values, the branches and releases too. Later, change them one by one: `koi set config code.small_changes --default`, and the same for the other two; branches, merging and releases are the part `git:` of `koi edit config`. `koi get project NAME` shows `small` or `normal` under CHANGES. koi looks only during setup: projects you already had keep their settings.

If the project seems to use a database or data folder, koi then lists them and asks which ones agents may use (saved as `runner.mounts`; `--yes` accepts all, see [data](data.md)). With kAI you choose them in the chat or later with `koi describe todo DATA A1`.

NEXT STEPS, printed at the end, lists what is still missing for the AI tools this project uses, with the exact install and login step of each ([per tool](executors.md#what-koi-doctor-checks-per-tool)). `koi doctor` runs the same checks at any time.

CI is detected without AI (`src/koi/ci.py`): `.github/workflows` and `.gitlab-ci.yml` give the install and test commands and the runtime versions CI covers (matrix `python-version`/`node-version`/`go-version`, `actions/setup-*`, `image: python:3.x`); without CI it falls back to the guesses below and reports `found=False`. `koi doctor` shows the verify and check commands with their source, the CI runtime versions, and warns about versions not installed here (local runner). The test command is the first one the CI files run (also inside multi-line `run: |` blocks); without one, it and the branch are guessed from the repo (package.json `scripts.test`, pytest/pyproject, Makefile `test`, `go.mod`, `Cargo.toml`; `main`/`master`/current branch). Then koi runs `koi doctor` and prints a numbered **NEXT STEPS** list with only what is still missing (Claude token, agent image, Docker, git remote, `koi up -d`), plus how to give the first idea and the dashboard URL. For scripts, pass flags (`--name --auto-merge --verify --runner --branch`) or `--yes` to accept the defaults without asking; without a terminal koi never asks. `koi create project --repo` always asks the short questions and never opens kAI.

`koi create project NAME --idea "…"` starts a new project from the terminal. The dashboard creates new projects only; add an existing repository with `koi init` in its folder or `koi create project --repo PATH`.

**Hand-edited tickets.** koi repairs an unquoted single-line value that contains `: ` (it keeps the text), but quoting a title with `: ` or `#` is still best. A `T-*.md` file is broken when its header does not parse, it has no header or no `id`, the `id` does not match the file name, or another file already has the same ticket number (koi keeps using the first readable one by name). A broken file is never a card: it is shown as `broken: <file>, line X: <error>` with its fix in `koi status` and a red dashboard banner, is skipped by koi (one notification) and still keeps its number (new IDs come from file names, `handoffs/` and `.next_id`, never from headers). Fix the file; `koi doctor` re-checks.

**Self-contained.** Roles ship in `src/koi/roles`, and agents run in the `koi-agent` image (the agent CLIs: Claude Code by default, [others](executors.md) when the config needs them; `koi doctor` shows the Claude Code version). Both runners give the agent an empty per-run HOME and pass `--setting-sources project`, so your own `~/.claude` (CLAUDE.md, agents, skills, hooks, MCP) never affects agents and runs behave the same on every machine; only the repo's own `.claude/` applies. The local runner therefore also needs `CLAUDE_CODE_OAUTH_TOKEN` in `~/.koi/config/secrets.env` (`claude setup-token`) instead of your own login. The verify command (`commands.verify` in the project's yaml) still runs with your normal environment.

## Update

`koi update` installs the newest release (the highest `vX.Y.Z` tag of the source repo; `main` when there are no tags yet, with a note) with the same method install.sh used (`uv tool install --force`, `pipx install --force` or `~/.koi/venv/bin/pip install --upgrade`, never a different one). `koi update --version 0.3.0` installs tag `v0.3.0`. Afterwards it rebuilds only the images whose code changed (the agent image and the dashboard carry a `koi.code` label; without Docker it warns and skips this) and, if koi was running, stops it and starts it again with the new `koi` binary (`koi up -d`). The install method, source URL, version and `koi` path live in `~/.koi/state/install.json`; without that file (a git checkout with `pip install -e`) `koi update` refuses: update with `git pull` / `pip install -U` yourself. With `git.self_update` on and an `install.json`, koi runs the same update after merging a change to itself and then restarts.

The installed package never needs the git checkout: roles, the agent `Dockerfile` and the web assets ship inside the package (a test runs koi from a copy of `src/koi` alone).

**`koi doctor`** checks Docker, the agent image, the logins of your AI tools, MCP servers (a real probe), skills, routines, CI runtimes, every ticket file's header, the last [test results on GitHub](merging.md#tests-on-github) and the size of the [runs folder](storage.md#how-long-run-folders-stay). [What it looks like](glance-more.md#koi-doctor).

**Runtime parity.** `koi doctor` compares the code of every place koi runs (`src/koi/parity.py`, no AI): this CLI, the running `koi up` supervisor (`version` and `code_hash` in `state.json`; an older file without `code_hash` is compared by version only) and the koi-dash container (its `koi.code` label). Parts that are not running are skipped and named in the result (e.g. `supervisor skipped (not running)`). A mismatch is a `runtime parity` warning with the fix (`koi down && koi up`, `koi dash`), becomes the health alert `health:runtime parity` (and on koi's own project a bug ticket), and the health scan runs again about 5 minutes after every release and self-update.

## Uninstall

`koi uninstall --dry-run` lists what would happen, in order: stop koi; remove containers named `koi-*` (runs, verify, dashboard, kAI; nothing else); remove the projects' own agent images, `koi-agent:*`, the dashboard image and `koi-kai:latest`; remove the docker volume `koi-kai-run`; remove the login service if installed; uninstall the tool (`uv tool uninstall koi-factory`, `pipx uninstall koi-factory`, or delete `~/.koi/venv`, last); remove `~/.local/bin/koi` only if it points into that venv or is the recorded `koi` path. `~/.koi` (tickets, run history, `.env` tokens) is **kept** by default: in a terminal koi asks `Delete ~/.koi? … [y/N]`; `--purge` deletes it without asking, after printing how many tickets, databases and `.env` files are lost; with `--no-input` and no `--purge` it is kept. Project repositories are never touched (and `~/.koi` is kept if one lives inside it): koi deletes only paths inside `~/.koi` or the recorded `koi` path.
