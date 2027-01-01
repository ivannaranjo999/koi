# Executors (agent tools) and how to write an adapter

A runner only starts `ctx/run.sh`. The tool inside it is an *executor* in `src/koi/executors/`.
Built in: `claude` (default), `codex` (OpenAI Codex CLI), `copilot` (GitHub Copilot CLI), `gemini` (Google Gemini CLI), `local-ai` (the
Codex CLI on your own OpenAI-compatible server), and the stage-only `command` (no AI).
Select one with `tool:` per project or per workflow stage ([settings](settings.md)): `koi set config tool codex` for
the project, `koi set workflow --stage ID tool=NAME` for one stage.

## Choosing the tool

- `tool:` (per project, optional, default `claude`) picks the executor (agent tool) that runs the roles; `claude` is Claude Code; `codex` is the OpenAI Codex CLI (`codex exec --json`, billed as API; it needs no koi-managed secret: log in or set `OPENAI_API_KEY` in your own Codex setup, your own `~/.codex/config.toml` does not reach a run; `local-ai` is the same CLI on your own OpenAI-compatible server, set in `local.*`, see [below](#local-ai); the role prompt is prepended to the ticket prompt, and with no auth the run fails with Codex's message in `out/stderr.log`); `copilot` is the GitHub Copilot CLI with your Copilot plan, logged in with `COPILOT_GITHUB_TOKEN`, see [below](#copilot-specifics); `gemini` is Google's Gemini CLI, logged in with `GEMINI_API_KEY` or your Google login, see [below](#gemini-specifics). A stage's `tool:` in `workflow:` overrides it for the runs that start while a ticket is in that stage, so one pipeline can mix tools. Set it with `koi set workflow --stage ID tool=NAME` (`tool=default` removes it; a preset is written out as its stages first); the project default is `koi set config tool codex`. In a workflow with a `planned` stage (named Ready), the first build run of a planned ticket starts there, so put `tool:` on `planned` for that run; `in_progress` covers the build's continuation runs and bounces. An unknown name fails the config load (and `koi set config tool` / `koi set workflow` checks); a run that cannot start with its tool sends the ticket to `needs_human` with the reason. Old config files without the key keep running `claude`.

## Agent image
The Docker agent image installs only the CLIs in the build arg `KOI_TOOLS` (default `claude`):
`koi run image --tools claude,codex`. The image gets a `koi.tools` label so `koi update` rebuilds with the same
list. The tools come from config: every enabled project's `tool`, `fallback_tool` and stage `tool` (`src/koi/image_tools.py`),
always joined with the tools the image already has, so a rebuild never drops one. The first build has no image to join
with: it installs only the chosen tools and what the projects need, and claude when that names nothing. kAI needs claude
in the image. Without `--tools`, `koi run image` uses that list plus the setting `new_project_tool` and the tools in the
variable `KOI_TOOLS` (`install.sh` sets it), and prints `tools: claude,codex (from config)`. When config needs a tool the image lacks, the `image_rebuild`
idle job rebuilds it ("rebuilt; added codex") and the dashboard banner says `koi run image --tools claude,codex`. A new tool that needs a binary in the image adds a `case ",$KOI_TOOLS," in *,<tool>,*)` step to
`src/koi/agent_image/Dockerfile` and its name to `IMAGE_TOOLS` in `runners/docker.py`; one that runs on another
tool's CLI (`local-ai` on codex) goes in `CLI_OF` in `image_tools.py`. A user image set in
`runner.image` (built elsewhere, no `koi.code` label) is never rebuilt by koi.

### Tool versions
With `runner.tool_versions: latest` (default) the job `tool_update` keeps the CLIs in the image current. Once a week, also while agents
work, it asks the npm registry for the newest version of every tool in the image. When one is newer it:

1. builds an image with the new versions under a temporary tag;
2. checks it: `<tool> --version` gives the new version, then one tiny prompt per model of each tool the project uses (small, medium,
   large, so the cheapest first), run with koi's own command line. The result names the model that answered, e.g.
   `claude 2.1.355 -> 2.1.400 (haiku ran claude-haiku-...; ...)`; codex does not say which model it ran;
3. gives it the image's tag. Running agents keep the image they started with; new runs use the new one.

If the build or the check fails, the old image stays and `koi get todo` and `koi status` show a `TOOLS` item with the error
(`koi describe todo TOOLS update`, `koi delete todo TOOLS update`). koi tries again a week later; `koi run job tool_update` tries at once.
No network, no Docker or a reached usage limit is not a failure: koi tries again after 24 hours. The job does not start by
itself while koi is paused. Projects that share an image share the result.

- Prompts that cost money or quota are skipped, so only `--version` is checked: Claude with `billing.mode: api`, and codex, copilot and gemini always
  (a Copilot prompt takes a premium request of your plan). `local-ai` is covered by the codex version check; no prompt goes to your server.
- `runner.tool_versions: pinned` stops the updates. Run `koi run image` to go back to the versions in the Dockerfile (codex, copilot and gemini have
  no pin there: a build without Docker's cache takes the newest). One project with `pinned` is enough for every project that uses the same image.
- Rebuilds (`koi update`, `image_rebuild`, `koi run image`) keep an updated version, recorded in the image label
  `koi.tool_versions`, unless the Dockerfile names a newer one.
- `koi doctor` shows `<tool> version` with the newest release. `jobs.disabled: [tool_update]` turns off only the job.

- A project with [its own image](getting-started.md#an-agent-image-with-the-projects-versions): all of this happens to the shared image, then the project's is built on it again.

### During a usage pause
While koi waits for tokens, at most once a day, the job `image_refresh` does the slow image work, without an AI:

- **Base image:** it pulls the image the Dockerfile starts from (`node:22-bookworm-slim`). When that has an update, koi rebuilds the agent
  image on it with exactly the tool versions it had (also with `tool_versions: pinned`), checks that every tool still starts with
  that version, and swaps the image in. If the build or the check fails, the old image stays and you get a message.
- **Next tool update:** when the weekly `tool_update` is due now or within a day and a tool has a newer version, koi builds that image ahead under
  the temporary tag (`koi-agent:latest-tools`). The new versions are not used yet: their check needs tokens, so
  `tool_update` checks and swaps them after the pause, with the build taken from Docker's cache. Never with `tool_versions: pinned`.

Without network koi tries again after 6 hours. An image koi did not build is never touched. `koi run job image_refresh` runs it now;
`jobs.disabled: [image_refresh]` turns it off.

### Package cache
Every run starts with an empty home folder. So that it does not download the same packages again, the runs of a project share a folder with
pip's and npm's downloads (`PIP_CACHE_DIR`, `npm_config_cache`), with the docker and the local runner. It is
`~/.koi/state/projects/<n>/package-cache`, is never shared between projects, and `koi run ci-check` does not use it. `run_cleanup` deletes
once a day what was not used for longest until the folder is under `runner.package_cache_gb` (default 5; 0 turns the cache off and empties it).

### Variables of the test command
Many projects only run with some variables set, and their test command shows them: `PYTHONPATH=src python3 -m pytest -q`,
`NODE_ENV=test npm test`. koi reads the `NAME=value` words in front of the commands in `commands.verify` and sets them for every agent
run (builder, uiux, reviewer, conflict resolver, your own roles), with the docker and the local runner, so an agent's own command has them
too. The prompt names them. There is nothing to configure (`src/koi/verify_env.py`).

- **Paths:** relative entries of search paths (`PYTHONPATH`, `NODE_PATH`, `CLASSPATH` and similar) become absolute, so they also work in a
  subfolder; `cd api && PYTHONPATH=src pytest` gives `api/src`. Every other value stays as written.
- **Left out:** values with `$`, backticks, `~` or a backslash; a name that gets two different values (`A=1 x && A=2 y`); a command line with a
  subshell `( )`; names koi, the agent tool or the shell need (`HOME`, `PATH`, `LD_PRELOAD`, `NODE_OPTIONS`, proxies, `GIT_*`, `CLAUDE_*`,
  ...); and anything that looks like a secret, by name (`SECRET_KEY`, `DB_PASSWORD`) or value (a password in a URL). Agents still see those
  in the test command itself.
- **Unchanged:** the commands koi runs itself (merge and release tests), a stage with `tool: command`, and the app of `runner.app_command`.

A new tool in `IMAGE_TOOLS` also needs a line in `PACKAGES` (`src/koi/tool_versions.py`): npm package, build argument, binary.

## The contract (`koi.executors.Executor`)
| member | meaning |
| --- | --- |
| `name` | registry key, the value of `tool:` |
| `stage_only` | `True` = only a workflow stage may pick it (like `command`) |
| `needs` | `Needs(binary, env, billing)`: CLI on PATH, env var names koi passes into the run, `subscription` / `api` / `none` |
| `script(spec, root)` | the command line(s) of `ctx/run.sh`. `root` is the agent root (`/work` in Docker). It runs in `repo/` |
| `finish(spec)` | optional hook after the run exited (not on timeout/stop); normally `return None` |
| `parse_usage(workdir)` | read `out/` after the run and return `Usage` (tokens, cost, `is_error`) or `None` |

## What a run must produce
- Prompts in `ctx/`: `system.md` (stable role prompt) and `prompt.md` (the ticket prompt).
- Your script writes the tool's stdout to `out/stream.jsonl` and stderr to `out/stderr.log`. `run.sh` itself
  records the exit code in `out/exit_code`; do not write that yourself.
- The agent (not the adapter) writes `out/handoff.md` and `out/result.json`, because the prompt tells it to.
  If they are missing the engine treats the run as failed.
- `parse_usage` returns a `Usage` with `is_error=True` until it saw a clean finish; keep unknown numbers at 0.

## Writing one (template: `src/koi/executors/codex.py`)
1. Create `src/koi/executors/<tool>.py` with a class that has the members above; quote every path and value
   with `shlex.quote`.
2. If the tool has no system-prompt flag, feed one stdin: `< <(cat ctx/system.md ctx/prompt.md)`. Process
   substitution (run.sh is bash) keeps `$?` the tool's own exit code.
3. Give it the sandbox that lets it edit `repo/` and write `out/` (codex: `--sandbox workspace-write --add-dir out`).
   Pass the model only from `spec.model` (config; empty = pass none, the tool uses its default); never invent model names.
4. Call `register(MyExecutor())` at the bottom and import the module in `_load_builtin()` in
   `executors/__init__.py`. `executors.get(name)` then finds it and unknown names list the known ones.
5. Add `tests/test_executor_<tool>.py`: assert the generated script text and `parse_usage` on a sample
   file. Tests never call the real CLI.
6. List it in the `tool` setting in docs/settings.md setting, add it to the agent image if it needs a binary, and add a `CHANGELOG.md` line.

## Usage gate per tool

Only claude runs wait for the Claude subscription (`claude -p "/usage"`). Every other tool has its own caps
(`budget.tool_gate`), however it is billed:

| cap | applies to |
| --- | --- |
| `tool_limits.<tool>.runs_per_day` | every tool except claude (`command` stages are never capped) |
| `billing.per_day_usd` / `per_month_usd`, on that tool's own recorded cost | tools with `Needs.billing == "api"` |
| a 30 minute hold after a run ended on the tool's own usage limit (`koi.tool_hold`) | every tool except claude |

A cap holds only that tool's runs, and the reason starts with the tool's name (`codex: 20 runs today, limit 20 ...`).
`koi resume --force` ends the 30 minute hold early.

Every AI tool, claude too, also waits a few minutes after a run ended on an outage of its AI service (`koi.outage`, see
[workflow.md](workflow.md)). An executor helps by setting `Usage.api_status` (the HTTP status) or keeping the error text.

A project that uses claude nowhere (`tool`, `fallback_tool`, a stage's `tool`) never reads `/usage` and never pauses for
it, also with `billing.mode: subscription`. Changing the tool while koi runs takes effect at the next tick.
In a project that mixes tools, Claude's gate pauses only the claude stages, and the pause names Claude.

## What `koi doctor` checks per tool
`koi doctor` and the NEXT STEPS of `koi init` / `koi create project --repo` name only the tools a project uses: its `tool`,
`fallback_tool` and each stage's `tool`. Docker, image and git checks are for everyone.

| tool | checks | step when it is missing |
| --- | --- | --- |
| claude | CLI (local runner), `CLAUDE_CODE_OAUTH_TOKEN` or with api billing `ANTHROPIC_API_KEY`, `/usage` with a subscription | `claude setup-token`, or an API key |
| codex | `codex` on PATH or in the agent image, a login | `codex login`, or `OPENAI_API_KEY` in `~/.koi/config/secrets.env` |
| copilot | `copilot` on PATH or in the agent image, a token | `COPILOT_GITHUB_TOKEN` in `~/.koi/config/secrets.env` ([how](#copilot-specifics)) |
| gemini | `gemini` on PATH or in the agent image, a login | `GEMINI_API_KEY` in `~/.koi/config/secrets.env`, or run `gemini` once and choose Login with Google ([how](#gemini-specifics)) |
| local-ai | `codex` as above, then the [server and model](local-ai.md#4-check-it) | start the server, set `local.base_url` and `local.model` |

`codex`, `copilot` and `gemini` also get a hint while they have no `tool_limits.<tool>.runs_per_day`.
A missing CLI or login of `codex`, `copilot`, `gemini` or `local-ai` fails the doctor when it is the project's `tool`; when only a stage or the
fallback uses it, it is a warning. The image is not searched for a CLI while Docker or the image itself is missing.

## codex specifics
`codex exec --json --skip-git-repo-check --sandbox workspace-write --add-dir <root>/out -C <root>/repo --model <model> -`.
koi names no Codex model by itself: `--model` is left out, Codex uses its own default model and the run row says
`codex default`. To choose models, name one per tier (koi never guesses them, so use names your Codex version knows):

```yaml
models:
  tools:
    codex: {small: NAME, medium: NAME, large: NAME}
```

or `koi set config models.tools.codex.small NAME`. Routing, escalation, a stage's `model:` and fallback runs then use these
names, and koi learns from Codex runs apart from Claude's; learning needs three different names. A tier you leave out uses
Codex's default. A ticket or role `model` may be a tier (`large` = the tool's large model) or a name, passed as written
(a Claude name such as `opus` is left out). Older configs that put Codex names in `models.small|medium|large` still work
while `models.tools.codex` is not set, but Claude runs read those too: move them to `models.tools.codex`. The path is tested end to end with a fake CLI: see [testing](testing.md).
Billing is `api`; koi passes the tool's own login, never Claude's: set `OPENAI_API_KEY` in
`~/.koi/config/secrets.env` (passed by name, never on a command line) or run `codex login` on the host; the host
`auth.json` (`$CODEX_HOME` or `~/.codex`) is mounted read-only into the run's HOME (symlinked by the local runner).
Read-only means Codex cannot refresh a ChatGPT login inside a run: re-run `codex login` when it expires. A run has its
own empty HOME, so a provider in your `~/.codex/config.toml` does not apply; for a local server use `local-ai`. Usage comes from `turn.completed`
events (`input_tokens`, `cached_input_tokens`, `output_tokens`); Codex reports no cost, so cost is 0.0.
Check flags with `codex exec --help` for your installed version.

## copilot specifics
The GitHub Copilot CLI (npm `@github/copilot`, needs Node 22 or later). Microsoft Copilot, the chat app, is something else and is not supported.

`copilot --output-format json --allow-all-tools --no-ask-user --no-auto-update --add-dir <root>/out --add-dir <root>/ctx [--model <model>]`,
run in `repo/`, with `ctx/system.md` and `ctx/prompt.md` on stdin.

- **Login:** create a fine-grained personal access token on GitHub with the permission "Copilot Requests" and add it as
  `COPILOT_GITHUB_TOKEN=...` to `~/.koi/config/secrets.env`. It is passed by name. koi cannot use the login the CLI keeps
  on your machine, and it never gives a run your `GITHUB_TOKEN`, which has rights on the repository.
- **Use it:** `koi set config tool copilot`, `koi set config fallback_tool copilot` or
  `koi set workflow --stage ID tool=copilot`; for Docker add it to the image: `koi run image --tools claude,copilot`.
- **Models:** without a name Copilot picks its default model (`copilot default` in the run row). Name one per tier with
  `koi set config models.tools.copilot.small NAME` (also `medium`, `large`). Names are passed as written, `claude-...` too,
  because Copilot serves Claude models under its own names; only the bare `haiku`, `sonnet`, `opus` and `fable` are left out.
- **Usage:** billing is `subscription`: runs use the premium requests of your Copilot plan. koi cannot read what is left and records
  cost 0, and only the tokens the CLI reports. Cap the runs with `tool_limits: {copilot: {runs_per_day: 20}}`.
- **MCP:** a stage with `mcp:` servers is refused on copilot; use claude or codex for it.
- **Isolation:** koi does not pass `--allow-all-paths`, so the CLI's own path check keeps it to `repo/`, `out/` and `ctx/`. With the
  local runner that check is all there is around its shell tool, which runs as you; use the Docker runner for real isolation.
  The local runner drops `COPILOT_HOME`, `GH_TOKEN` and `COPILOT_ALLOW_ALL` of your shell, so they change neither login nor permissions.
- The AWS Copilot CLI has the same binary name: `copilot --version` tells which one is on your PATH.

These flags and the output format have not been tried with a real account yet; compare them with `copilot --help` for your version.
The path is tested end to end with a fake CLI: see [testing](testing.md).

## gemini specifics
Google's Gemini CLI (npm `@google/gemini-cli`).

`gemini --output-format stream-json --approval-mode yolo --include-directories <root>/out,<root>/ctx [--model <model>]`,
run in `repo/`, with `ctx/system.md` and `ctx/prompt.md` on stdin.

- **Login:** add an API key from Google AI Studio as `GEMINI_API_KEY=...` to `~/.koi/config/secrets.env`. It is passed by name.
  Or run `gemini` once on this machine and choose Login with Google (there is no login command): koi then mounts
  `~/.gemini/oauth_creds.json`, and only that file, read-only into the run (the local runner links it) and sets
  `GOOGLE_GENAI_USE_GCA=true`. When both are there, the key is used. The terms of your Google account apply to these runs.
- **Expired login:** a run cannot save a refreshed Google login. When runs fail at the login, run `gemini` on this machine
  again, or use a key.
- **Use it:** `koi set config tool gemini`, `koi set config fallback_tool gemini` or
  `koi set workflow --stage ID tool=gemini`; for Docker add it to the image: `koi run image --tools claude,gemini`.
- **Models:** without a name Gemini picks its default model (`gemini default` in the run row). Name one per tier with
  `koi set config models.tools.gemini.small NAME` (also `medium`, `large`). Claude names are left out.
- **Usage:** tokens come from the `stats` of the last event; `input_tokens` includes the cached ones. The CLI reports no cost, so
  koi records 0 and a budget in dollars cannot stop these runs, although Google bills a paid key. Cap them with
  `tool_limits: {gemini: {runs_per_day: 20}}`. A quota error holds the tool like any usage limit.
- **MCP:** a stage with `mcp:` servers is refused on gemini; use claude or codex for it.
- **Isolation:** `yolo` approves every tool call. The CLI's file tools stay in `repo/`, `out/` and `ctx/`, its shell tool does not, and koi
  starts no sandbox of the CLI. The agent container is the boundary: with the local runner an agent can run any command as
  you, so use the Docker runner. koi also marks `repo/` as trusted, so Gemini settings in your repository (`.gemini/`) apply.
  The local runner drops `GOOGLE_API_KEY`, `GOOGLE_GENAI_USE_VERTEXAI`, `GOOGLE_GENAI_USE_GCA`, `GEMINI_CLI_HOME` and
  `GEMINI_SYSTEM_MD` of your shell, so they change neither the account nor the prompt.

These flags and the output format have not been tried with a real account yet; compare them with `gemini --help` for your version.
The path is tested end to end with a fake CLI: see [testing](testing.md).

## local-ai
Runs on a model on your own hardware: the Codex CLI is the agent loop and talks to one OpenAI-compatible server
(Ollama, llama.cpp, LM Studio, vLLM). Everything is set in koi; no file in your home is read.
Setup guide, model choice and the `koi doctor` checks: [Local AI](local-ai.md).

```yaml
local:
  base_url: http://localhost:11434/v1   # as seen from this machine
  model: qwen2.5-coder:14b              # required
```

Set the model first (`koi set config local.model qwen2.5-coder:14b`), then use it in one or more of three ways:
- **Main tool:** `koi set config tool local-ai`.
- **Fallback while Claude is paused:** `fallback_tool: local-ai`. Every agent stage may fall back, but only for
  small tickets; `risk: sensitive` tickets and `command` stages never do.
- **Chosen stages:** `koi set workflow --stage ID tool=local-ai`.

Good to know:
- Every local-ai run uses `local.model`, unless `models.tools.local-ai.<tier>` names another model of the same server
  for the tier; other ticket and role models are ignored.
- Runs cost 0 and never wait for the Claude usage gate. Cap them with `tool_limits: {local-ai: {runs_per_day: 20}}`;
  the cap counts fallback runs too.
- **API:** the server must offer `/v1/responses` (recent Ollama versions do). It is the only API current Codex CLI versions speak.
- **Docker runner:** `localhost`, `127.0.0.1` and `::1` in `base_url` become `host.docker.internal` inside the
  container (koi adds that name on Linux too). On Linux the server must listen beyond 127.0.0.1, because containers
  reach the host through the Docker gateway: for Ollama set `OLLAMA_HOST=0.0.0.0`. That also opens it to your network,
  so use a firewall or bind it to the gateway address (often `172.17.0.1`).
- **Key:** only if the server asks for one, set `KOI_LOCAL_API_KEY` in `~/.koi/config/secrets.env`. It is passed by
  name; `base_url` must not contain a login.
- The agent image needs the codex CLI; `koi run image` adds it when a project uses `local-ai`.
- Agents need a model that handles tool calls and a large context window; small models often fail to finish a ticket.

## Models per agent tool

koi picks a tier (small, medium, large) for each run and turns it into a model of the tool that runs it. `models.small`,
`models.medium` and `models.large` are the Claude models. Other tools get theirs under `models.tools`:

```yaml
models:
  small: haiku
  medium: sonnet
  large: opus
  tools:
    codex: {small: NAME, medium: NAME, large: NAME}
```

- A name that is not set means the tool's own default model: koi passes no model and the run shows as `codex default`
  (`local-ai` uses `local.model`). See [below](#codex-specifics).
- Fallback runs use the names of the fallback tool. `model: large` on a stage, ticket or role means the large tier of the tool.
- Model learning compares runs of one tool only, and is off for a tool (Claude too) whose three tiers are not three different names.
- `models.tools.claude.<tier>` (file only) overrides `models.<tier>`. An unknown tool or tier is a config error.
