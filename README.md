# koi 🐟

[![tests](../../actions/workflows/tests.yml/badge.svg)](../../actions/workflows/tests.yml)

> A self-hosted software team of Claude Code agents, run by an AI project manager.

You write a goal. koi turns it into tickets, hands them to agents (planner, programmer, UI/UX, reviewer, tester) running in containers, and tells you when something is ready to merge or needs you. It pauses and resumes around your Claude usage limits or your API budget.

```
goal ──► planner ──► programmer ──► reviewer ──► tester ──► ready to merge ──► you merge
            │             ▲             │           │
            └─ splits     └─ changes ───┴───────────┘
               big goals     requested / tests fail
```

**Status:** early (v0). It works end to end on a single machine. See [DESIGN.md](DESIGN.md) for the plan.

## Quick start

```sh
git clone https://github.com/ivannaranjo999/koi && cd koi
python3 -m venv .venv && .venv/bin/pip install -e .
export PATH="$PWD/.venv/bin:$PATH"

cd ~/Code/your-project            # any git repo with a main branch
koi init                          # creates ~/.koi/your-project/ (config, .env, board)
koi image build                   # docker runner: build the agent image once
claude setup-token                # subscription: paste the token into ~/.koi/your-project/.env
koi doctor                        # checks the setup and says exactly what to fix
koi goal "Add a --version flag to the CLI"
koi up                            # or: koi up -d   (background)
koi status
```

Want to try it without Docker? Run `koi init --runner local`. Agents then run on your machine with your normal Claude Code login. That is less isolated, so use it only for trusted repos.

## Commands

| Command | What it does |
|---|---|
| `koi init [repo]` | Set up koi for a git repo (`--billing api`, `--runner local`) |
| `koi up [-d]` · `koi down` | Start or stop the coordinator. Stopping interrupts runs; their work is kept and resumed. |
| `koi goal "…"` | Add a goal; the planner plans it or splits it into tickets |
| `koi new "…" --status planned` | Add a ready-to-build ticket yourself |
| `koi status` · `koi show T-3` · `koi logs T-3` | Board, one ticket, an agent's transcript |
| `koi retry T-3 [--note "…"]` | Send a ticket back to work after it needed you |
| `koi pause [T-3]` · `koi resume [T-3] [--force]` | Pause everything or one ticket |
| `koi usage` · `koi cost [today\|week\|month]` | Subscription usage (free) and spend per role |

Tickets are markdown files in `~/.koi/<project>/board/`. Open that folder in Obsidian or any editor. You can edit goals, plans and acceptance criteria. koi owns `status`, `attempts`, `branch` and the log.

## Billing, honestly

- **Solo developers:** sign in with **your own** Claude subscription. koi runs the official, unmodified `claude` CLI and reads your limits with `claude -p "/usage"`, which costs nothing. It slows down as you get near your limits, stops at `reserve_for_me` (30% kept for you by default), and resumes on its own at the reset time. Anthropic's usage limits assume ordinary individual use, so keep `max_parallel` modest.
- **Companies, or offering koi to others:** use an Anthropic API key, with caps per ticket, per day and per month.
- koi never collects, shares or routes anyone else's Claude login. See §7 of the design.

## Safety

Agents work in isolated checkouts and never push. The coordinator saves their work to a `koi/T-…` branch. Only after review and tests pass does it push that branch and open a PR (or send you a compare link). **You merge.** Agents get only the Claude credential, never your GitHub token.

## License

Apache-2.0
