"""The commented yaml text a new project's config file starts from (re-exported by config.py)."""

from __future__ import annotations

TEMPLATE = """\
# koi project configuration. Secrets never go here: shared ones in ../secrets.env,
# this project's own ones (they override the shared file) in {name}.env next to this file.
project:
  name: {name}
  repo: {repo}

tool: claude                 # the agent tool that runs the roles (claude = Claude Code); a stage's tool: overrides it
# local:                     # tool, fallback_tool or a stage's tool: local-ai = your own OpenAI-compatible server
#   base_url: http://localhost:11434/v1   # as seen from this machine (Ollama, llama.cpp, LM Studio, vLLM)
#   model: qwen2.5-coder:14b # required for local-ai
#   wire_api: responses      # responses | chat (only old Codex versions; an optional server key goes in secrets.env as KOI_LOCAL_API_KEY)

billing:
  mode: {billing}            # subscription (your own Claude plan) | api (ANTHROPIC_API_KEY)
  max_parallel: 2            # agents at once; on a subscription more agents only reach the limit sooner
  reserve_for_me: 0.3        # subscription: keep ~30% of each usage window for your own use
  pace: even                 # subscription: even (spread the 5-hour session and the week) | session | week | burst (use it up fast)
  pace_resume_margin: 2      # subscription: after a pacing pause go on this many points under the limit
  # api mode caps (USD)
  per_ticket_usd: 5
  per_day_usd: 30
  per_month_usd: 400

runner:
  kind: {runner}             # docker (isolated, recommended) | local (runs on this machine, less isolated)
  image: koi-agent:latest    # build with: koi system image build
  tool_versions: latest      # latest: koi updates the agent CLIs in the image weekly, after a check | pinned
  package_cache_gb: 5        # pip and npm downloads shared by the runs of this project (0 = off)
  cpus: "2"
  memory: 4g

limits:
  run_timeout_min: 45
  warn_quiet_min: 10        # warn (never stop) when a running agent wrote nothing for this long (0 = off)
  warn_no_change_min: 20    # warn when an agent that writes code changed no file for this long (0 = off)
  max_attempts: 2
  max_bounces: 3
  max_conflict_retries: 3   # merge conflicts (not counted as bounces) sent back for a rebase before a human is asked
  max_background: 2         # long non-AI commands (tests, git refresh) running at once beside the agents (min 1)
  max_checks: 1             # full checks at once, only for tickets with different files (each uses verify_cpus)
  verify_cpus: ""           # CPUs of the merge verify run ("" = half the machine's cores); pytest uses xdist -n when installed
  max_merging: 2            # more tickets than this waiting in Merging: no new builds until the queue drains
  conflict_resolver: true   # auto-merge conflicts: automatic rules, then a small resolver agent, then the programmer
  max_resolver_runs: 3      # resolver runs per ticket (successes count too); then a conflict needs a human (0 = unlimited)
  plan_ahead: 1             # planned-but-not-started tickets per project; other backlog tickets wait to be planned (re-plans and priority 1/2 are exempt)
  max_same_file: 1          # tickets that may work on the same file at once; the others wait until it merged (CHANGELOG.md never counts)
  learn_turns: true         # size each run's turn cap from past runs (role max_turns is the floor; false = fixed cap)
  max_turns_cap: 0          # highest learned turn cap (0 = 3x the role's max_turns)

git:
  remote: origin
  work_branch: {work_branch}          # agents branch from here and auto-merge lands here (same as release_branch: single-branch)
  release_branch: {release_branch}       # where releases live; koi never merges tickets into it directly when work_branch differs
  release: auto              # auto | manual: koi decides after each merge whether to release (koi release = by hand)
  release_every: 5           # merged tickets that justify a release on their own (0 = off)
  release_idle_blocked_hours: 24  # no open tickets, only ones waiting for you older than this: release (0 = off)
  release_max_wait_days: 3   # finished work with no clear release signal (docs-only, unsure) is released after this many days (0 = never force)
  release_debounce_minutes: 10  # after a merge wait this long (more merges may follow) before a feature_finished/release_every release (0 = off)
  release_ask_model: true    # unclear cases: ask the small model (never releases on a model error)
  push: true                 # push branches that pass review and tests
  auto_merge: {auto_merge}          # merge by itself after review + tests (false: you merge)
  verify_related_first: true # pytest verify: run tests related to the change first (fail fast), the full suite always follows
  open_pr: true              # when not auto-merging: needs GITHUB_TOKEN in {name}.env, else a compare link
  integrate_early: true      # after each merge, merge work_branch into the other in-flight ticket branches
  # conflict_rules:          # generated files: on a merge conflict take the base version and rebuild it
  #   - {{ glob: "docs/api/*.md", command: "make api-docs" }}

commands:                    # how to check, run and deploy the project
  verify: {verify}   # run on the merged code before pushing; empty = skip
  # deploy:                  # environments; the commands run on this machine with your keys, so only you set them
  #   dev:                   # what starts a deploy and what happens when it fails: docs/deploy.md
  #     run: "ssh HOST deploy.sh dev"
  #     after: merge         # merge | release | manual (default)
  #     health: "curl -fsS https://dev.example.org >/dev/null"  # optional, exit 0 = healthy
  #     health_wait_s: 60    # keep trying the health command this long
  #     timeout_min: 15      # limit of `run`

# data:                      # data on another machine; the commands are for this machine with your keys, so only you set them
#   remote:                  # koi fetches it and gives each run its own copy: docs/data.md
#     stats:                 # `run` writes files into the folder $KOI_DATA_DIR
#       run: scp HOST:/srv/app/stats.csv "$KOI_DATA_DIR/"
#       every_hours: 24      # how old the copy may get
#       timeout_min: 15      # limit of `run`

models:                      # koi picks per ticket: small → haiku, medium → sonnet, large → opus
  small: haiku
  medium: sonnet
  large: opus
  escalate_after: 2          # failures before a run moves up a tier; 1 = faster. Last allowed attempt and a stall also move up
  # quality_bias: quality    # cost | balanced | quality: opus for builder, programmer and reviewer on medium and large tickets
  #                          # (balanced: only large; cost: cheapest good-enough model). `koi models` shows the expected cost
  # routing:                 # tier per role and ticket size; a value here wins over quality_bias, e.g.:
  #   programmer: {{ medium: medium }}
  # tools:                   # models of the other agent tools per tier; without it a tool uses its own default model
  #   codex: {{ small: NAME, medium: NAME, large: NAME }}
  # effort:                  # thinking effort: default (Claude's own) | low | medium | high | xhigh | max
  #   programmer: {{ small: low, medium: default, large: default }}
  #   planner: {{ large: high, bug: high }}   # `bug` (planner, builder): bug tickets of any size
  # learning:                # koi learns from its own run history which model is good enough (all optional)
  #   enabled: true          # false = always use the routing above
  #   max_worse: 0.10        # a cheaper model may score this far below the best one (success rate)
  #   min_samples: 5         # judged runs a model needs per (role, complexity, risk) before it counts
  #   explore_rate: 0.1      # chance to try one tier below the default (never on sensitive tickets)
  #   half_life_days: 30     # older runs count half as much every N days
  #   damage_weight: 1       # how much reverts, later bugs and deleted tests lower a good run (0 = ignore)

brain:                       # project brain: short markdown notes agents read first (Obsidian-friendly)
  enabled: true
  # path: ~/Obsidian/{name}  # default: projects/{name}/brain under KOI_HOME
  # append_only: [Decisions.md, Log.md]  # notes agents only add lines to (never replaced)
  # skeleton: true         # code outlines per area (no AI) for planners; kept fresh while koi is paused

# knowledge:                 # notes from outside the repo that agents read first (copies; docs/knowledge.md)
#   sources:
#     - {{ path: ~/vault/{name}, read_first: [Agent Brief.md] }}

# proof:                    # run the change like a user before review
#   mode: require            # require | warn | off
#   run_command: ""          # how a user runs the product, e.g. koi --help
#   url: ""                  # page to screenshot once run_command serves it

telegram:
  chat_ids: []               # your chat id(s); bot token goes in secrets.env as TELEGRAM_BOT_TOKEN

# workflow: default          # default (builder + diff review) | design (default, with your OK on design work) | a list of stages
# sweep:                     # test sweeps while paused (on by default)
#   enabled: false           # false = never sweep
# runs:                      # folders of agent runs (transcripts, agent output)
#   keep_days: 90            # deleted this many days after the run; 0 = keep forever
# lane:                      # solo lane for small, normal-risk tickets (on by default)
#   solo: false              # false = every ticket goes through the reviewer
# auto_ideas:                # tickets koi files itself ("koi-autogenerated: ...")
#   enabled: false           # false = never file any (on by default)
#   max_open: 10             # stop filing while this many are open
#   max_per_day: 5
#   outcome_streak: 3        # alert after this many unverified/skipped/failed routine outcomes in a row

# roles:                     # override models, limits or tools per role
#   programmer: {{ model: opus, max_parallel: 1 }}
"""
