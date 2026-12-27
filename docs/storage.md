# Issue mirror and where koi keeps things

The issue mirror and the `~/.koi` layout.

### Issue mirror

With `issues.mode: mirror` koi keeps one issue per ticket current on your git host (GitHub, Gitea/Forgejo or GitLab): it is created with the ticket, updated on each status change, run start, merge, release and `needs_human`, and closed when the ticket is done. `issues.events` limits which events update the issue. The host and provider are detected from the git remote (`issues.provider`, `issues.base_url` override); the token comes from `GITHUB_TOKEN`, `GITEA_TOKEN` or `GITLAB_TOKEN` (env or koi's `.env` files, minimal scope: issues write on this repo). Without a provider or token koi logs one `issues` event and stays off. Mirror failures never change a ticket. Default `off`: no HTTP call, nothing stored.

What is mirrored: one issue per ticket (title `T-nnn: title`, a status/summary body with the branch and PR when known), labels `<prefix>:<status>`, `<prefix>:<kind>` and so on, and a hidden marker `koi:ticket=T-nnn` in the body. koi only edits issues that carry its marker and that it created; your own issues are never touched. Token scopes: GitHub fine-grained token with Issues read/write on this repo (classic: `repo`/`public_repo`); Gitea/Forgejo `write:issue` (and `write:repository` for labels); GitLab `api`.

- `koi system issues sync [-p project]` pushes every ticket now (ignores debounce and backoff, waits for the host) and prints created / updated / unchanged / failed counts. It says so when `issues.mode` is off or the provider or token is missing.
- `koi doctor` shows an `issues` line only when `issues.mode: mirror`: provider and repo, whether a token is set (never its value) and the host's answer. A missing token or a network failure is a warning, never a failure.
- Importing issues labelled `koi-idea` into tickets is future work.

### Where koi keeps things

Everything lives under `~/.koi` (set `KOI_HOME` to use another directory). Every path comes from `src/koi/paths.py`.

```
~/.koi/
  config/koi.yaml                machine-wide settings
  config/secrets.env             shared secrets, mode 600
  config/projects/<n>.yaml       per-project settings
  config/projects/<n>.env        per-project secrets (override secrets.env), mode 600
  projects/<n>/board/            tickets, project-summary.md, handoffs/ (human-readable)
  projects/<n>/brain/            the project brain (see above)
  projects/<n>/house-rules.md    the project's house rules, one `- name: text` per line ([House rules](roles.md#house-rules))
  kai/                           the kAI assistant's home, mode 700: brief, Claude Code settings, chats ([kAI](kai.md))
  state/koi.db                   machine-wide usage cache
  state/state.json, koi.pid      written by the running koi (read by the dashboard)
                                 (a heartbeat refreshes `updated` every 15 s during long steps; the dashboard shows `busy: <activity>` when it is older than 60 s but the pid is alive)
  state/install.json             how install.sh installed koi
  state/requests/                dashboard requests for the host
  state/config-backups/          copies of config files before `koi config` changed them (newest 20 per file)
  state/backups/                 daily archives of settings, boards and brains, mode 700 ([below](#backups))
  state/kai.json                 progress of the last kAI start asked for in the dashboard ([kAI](kai.md))
  state/kai-empty                empty file mounted over secret files in kAI's container ([kAI](kai.md))
  state/kai-empty-dir/           empty folder mounted over `state/backups/` there
  state/*.lock                   locks of the machine-wide jobs `backup` and `home_cleanup` (empty files)
  state/logs/koi.log             log of `koi up -d`; older parts: koi.log.1.gz to koi.log.3.gz
  state/projects/<n>/koi.db      run history, costs, events
  state/projects/<n>/runs/       per-run workdirs, transcripts, merge scratch checkouts (see below)
  state/projects/<n>/package-cache/ pip and npm downloads the project's runs share, under `runner.package_cache_gb` ([Package cache](executors.md#package-cache))
  state/projects/<n>/deploys/    output and exit codes of deploys, newest 20 per environment, mode 700 ([Deploys](deploy.md))
  state/projects/<n>/remote-data/ fetched copies of `data.remote`, one folder per source: current/, new/ while fetching, run/ (log), mode 700 ([Real data](data.md#data-on-another-machine))
  venv/                          only when install.sh fell back to a private venv
```

**Run folders** (`runs/<id>-<ticket>-<role>/`): `ctx/` and `out/` (prompt, handoff, transcript, proof) stay for a while ([below](#how-long-run-folders-stay)); `repo/`, `home/`, `data/` and `knowledge/` (copies, often several MB) are removed when the run ends, however it ends. If koi itself fails while processing a finished run, it first copies the agent's commits into your repo, marks the run `finish_error` and moves the ticket to `needs_human` (a merge-conflict resolver run counts as a failed try and the merge is retried). When `koi up` starts, it also removes copies left by ended runs, for example after koi was killed (event `run_copies_removed`).

#### How long run folders stay

The daily job `run_cleanup` (no AI, also runs beside agents) keeps `runs/` small. Days count from the end of the run:

| after | what happens | which runs |
| --- | --- | --- |
| 3 days | `ctx/` (prompt, brain copy, skills) and a leftover `home/` are deleted | ended runs of done and dropped tickets |
| 7 days | `out/stream.jsonl` is compressed to `stream.jsonl.gz`; `koi logs` and the dashboard read it as before | the same |
| `runs.keep_days` (90) | the whole folder is deleted | every ended run, also of an open ticket |

`koi config set runs.keep_days 30` deletes sooner, `0` keeps the folders forever (the first two steps still run). Running agents are never touched, nor folders that do not belong to a run koi knows. Costs, turns and outcomes are in `koi.db` and stay; the proof of a ticket is on the board and stays too. For a deleted run `koi logs` and the dashboard say that its files are gone, and `koi cost --overhead` no longer counts its turns before the first edit. `koi doctor` shows the size of the folder, `koi job show run_cleanup` what the last runs did, `koi job run run_cleanup` runs it now. It also keeps the [package cache](executors.md#package-cache) under its limit. Turn it off with `run_cleanup` in `jobs.disabled`.

#### Cleaning up ~/.koi, Docker and old branches

The daily job `home_cleanup` (no AI) waits until no agent of the project works, so it runs while koi is paused for tokens or between two runs:

- **Docker** (runner `docker`): removes this project's containers that stopped or never started, and koi's untagged images older than a day. Running containers, tagged images and everything that is not koi's stay.
- **Branches**: in the project's repository, removes the branches finished tickets left. A `koi/T-…` branch goes when its ticket is done, dropped or split **and** all its commits are in the work branch or the release branch. The same branch on the remote goes only when koi pushed it and `git.push` is on. Branches with other commits, of open or paused tickets, of tickets koi cannot find, checked-out branches and names that are not `koi/T-…` stay; `git.delete_merged_branch: false` keeps all of them. Worktree entries of git whose folder under `~/.koi` is gone are removed too; for all others there is `git worktree prune`. The event `branch_cleanup` (`koi logs --events`) names each removed branch with its commit, so `git branch NAME COMMIT` brings it back. `koi doctor` lists the finished tickets whose commits were never merged, with the command that shows them; koi never deletes those.
- **Databases**: gives free space in `koi.db` (the project's and the shared one) back to the disk, when it is at least 1 MB and 5% of the file.
- **Log**: a `koi.log` over 10 MB is compressed to `koi.log.1.gz`; the newest 3 stay.
- **Size limit**: `koi config set home_max_gb 20` keeps `~/.koi` under 20 GB. When it is bigger, koi deletes run folders of done and dropped tickets, oldest first and in every project, until it fits. Folders of open tickets, runs that ended in the last day, boards, brains, settings, databases and backups are never deleted for it. The default `0` means no limit.

The result says what was removed, for example `12 run folders of T-3, T-7 deleted (1.4 GB)`, and what failed; see it with `koi job show home_cleanup`. When nothing more may be deleted and `~/.koi` is still too big, it says so, and `koi doctor` warns (`koi home size`). `koi job run home_cleanup` runs it now. Turn it off with `home_cleanup` in `jobs.disabled`.

#### Backups

The daily job `backup` (no AI, also runs beside agents) writes one archive for all projects, `state/backups/koi-<UTC time>.tar.gz` (mode 600), and keeps the newest 7 (`backup_keep`, `0` = make none):

- **In it:** `config/koi.yaml`, `config/projects/*.yaml`, `config/skills/`, and of each project `board/`, `brain/`, `roles/` and `house-rules.md`.
- **Not in it:** `.env` files and their editor copies, run folders, databases (run history and costs), and a brain that `brain.path` puts outside `~/.koi`.
- **Secrets:** `koi config set backup_secrets true` also saves `config/secrets.env` and `config/projects/*.env`. These archives end in `-secrets.tar.gz`. They are not encrypted: only your user can read them, so take care where you copy them. Turning the setting off does not delete the ones already made. Agents and kAI never see them.

The archives are on the same disk as `~/.koi`: copy `state/backups/` to another machine to be safe from a broken disk. `koi job run backup` makes one now, and `koi doctor` shows the newest.

To restore, stop koi, unpack over `~/.koi` (files in the archive replace yours, others stay) and start it again:

```sh
koi down
tar -xzf ~/.koi/state/backups/koi-20261226T120000Z.tar.gz -C ~/.koi
koi up -d
```

**Upgrading from the old flat layout** (`~/.koi/config.yaml`, `~/.koi/<project>/koi.yaml`, …): the first `koi` command of the new version (except `koi down` and `koi doctor`) moves everything to the layout above, once. It refuses (nothing moved) while the old koi is running or an agent run is still alive: `koi down` stops the old koi, then start again with `koi up`. Runs left marked running by a koi that crashed or a machine that rebooted do not block it: the new koi marks them interrupted and restarts them. It never overwrites an existing file, logs each `moved A -> B`, writes `state/backup-<time>.tar.gz` (mode 600) with your old config and `.env` files, rewrites run paths in the run history, and builds `config/secrets.env` from the first project's tokens. Per-project `brain/`, `brain-pending/` and any other folder move to `projects/<n>/`; a folder with only brain dirs (no `koi.yaml`) becomes `projects/<n>/brain`. `state.json`/`koi.pid` already written by the new koi are kept (the old ones are dropped) and the old `koi.log` is kept as `state/logs/koi.log.pre-migration`. `koi doctor` only reports leftovers and unknown items in `~/.koi` with a suggested fix (it never migrates). `~/.koi/README.md` explains the tree.

Secrets precedence, per project: the real environment wins, then `config/projects/<n>.env`, then `config/secrets.env`. Empty `KEY=` placeholders are ignored. `GITHUB_TOKEN` from a project file stays with that project (it is not put into koi's shared process environment). koi creates the `.env` files with mode 600 and `koi doctor` checks it.
