# Real data for agents

`runner.mounts` lists data an agent may use (a database, a folder of samples). Unset means "not decided yet"; `[]` means "no data".

```yaml
runner:
  mounts:
    - ~/data/shop.db                     # snapshot (default)
    - {path: ~/data/photos, mode: ro}    # the original, read-only
    - {path: scratch, mode: rw}          # the original, writable: agents can change it
  mount_copy_max_mb: 500
```

Relative paths are relative to the project repo; `~` is your home.

## Modes
- `snapshot` (default): each run gets its own copy; the original is never touched and changes are lost.
- `ro`: the original, read-only.
- `rw`: the original, writable. It counts only in the project's own file (`koi edit config`, or `koi set config runner.mounts` with `-p NAME`): an `rw` entry under `defaults:` in koi.yaml is mounted read-only, and `koi set config` refuses to write one there. Paths you allow in Needs you are always snapshots.

The setting `runner.mounts_rw` is gone. In a file from before, `rw` entries without `mounts_rw: true` were mounted read-only, so koi changes them to `ro` once and says so; write `rw` again if agents may change that original. koi keeps the list of checked files in `config/projects/.checked`; a project koi creates is on it from the start. When that list or an old config file is put back, koi checks the files again.

## Detection at `koi init`
When `koi init` opens [kAI](kai.md#setup-mode-koi-init), it does not ask this: what it found is saved as the open item "Choose data for agents" (`koi describe todo DATA A1`), and kAI goes through it with you.

`koi init` (and `koi create project --repo`) looks for data the project uses, without AI (`src/koi/datadetect.py`):
- untracked and ignored files: SQLite files (`*.db`, `*.sqlite`, `*.sqlite3`, checked by their header) and folders named `data`, `var`, `instance`, `storage`, `uploads` or `media` (at most 2000 files looked at);
- strings in tracked `*.py`, `*.js`, `*.ts`, `*.toml`, `*.yaml`, `*.yml`, `*.json` and `*.ini` files (at most 300 files of up to 200 KB): `sqlite:///...`, `file:....db`, bind volumes in `docker-compose*.yml`, and absolute paths that exist on this machine.

It prints a numbered list with size and why (`file:line`, never the line itself), all checked. Enter keeps all, `1 3` keeps only those, `none` saves `[]`. `--yes` saves the whole list without asking. Without a terminal and without `--yes` nothing is saved, so the question stays open. When nothing is found, nothing is asked or saved.

Never proposed, besides the list below: `.env*` files (never even read), the repo itself or a folder above it, paths git tracks completely, dependency and build folders (`node_modules`, `.venv`, `vendor`, `dist`, ...), system folders (`/usr`, `/etc`, ...), top-level folders such as `/tmp`, koi's own folder, and a path inside an already proposed folder.

## Choosing later (`koi get todo`)
A project where `runner.mounts` was never set gets one item in Needs you, `DATA A1` "Choose data for agents". koi looks with the same detection at the first tick after it starts and then once a day until it finds something; nothing found means no item. The list stays as it is until you answer. Agents work without the data meanwhile: nothing waits for your answer.

```sh
koi get todo                       # DATA rows come after the ticket rows
koi describe todo DATA A1          # the paths, numbered, with size and where koi saw them
koi approve DATA A1               # allow all (asks first; --yes skips the question)
koi approve DATA A1 --only 1,3    # allow only these (`none` = no data)
koi delete todo DATA A1           # no, and never ask again
```

The dashboard has the same: Allow and Skip in Needs you ([dashboard](dashboard.md#summary)).

Allowed paths are added to `runner.mounts` in the project's config, as snapshots, and used from the next run. With `runner.mounts` set (also `[]`) there is no such item.

### Paths agents ask for
An agent that misses a database or folder can name it in `result.json` and keeps working without it:

```json
"data_paths": [{"path": "~/data/shop.db", "why": "the report needs real orders"}]
```

Each new path becomes an item `DATA R1`, `R2`, ...: `koi approve DATA R1` adds it to `runner.mounts`, `koi delete todo DATA R1` skips it. This also works with `runner.mounts: []`.

- Each path is asked once, whichever ticket or agent names it. koi remembers skipped paths, dismissed proposals and paths left out with `--only`, and does not ask for them again; add one to `runner.mounts` yourself if you change your mind.
- Not listed: secret paths (below), paths missing on this machine, the repo itself or a folder above it, koi's own folder, paths already in `runner.mounts` or in the open proposal, malformed entries, and more than 10 paths from one run.
- koi tells you about new items in one message, at most once a day.

## What is never offered
`~/.ssh`, `~/.gnupg`, `~/.claude`, `~/.aws`, `~/.config/gcloud`, `~/.azure`, `~/.kube`, `~/.docker`, browser profiles, koi's `config/` folder, a koi backup with secrets, any `.env` / `*.env` file, any `docker.sock`, your whole home folder and `/`. A path that contains one of these is refused too, with the reason: `~`, or a folder with an `.env` file or a `docker.sock` anywhere inside (the reason names the file). A folder koi cannot read completely is refused. Paths missing on this machine are skipped.

## How a snapshot is made
1. SQLite files are copied with SQLite's backup API (a consistent copy, also in WAL mode); the same inside a copied folder. The original is only ever opened read-only. Where that fails, or would create `-wal`/`-shm` files beside it (a WAL database no program has open), koi copies the database files and lets SQLite recover the copy.
2. Otherwise `cp -a --reflink=auto`, falling back to a plain Python copy.
3. A path inside the repo that git does not track is copied to the same place in the run's clone and added to its `.git/info/exclude`; a tracked path is already in the clone. In a folder that mixes both, only the untracked and ignored files are copied; tracked files stay as the run's branch has them. If a symlink on that branch leads out of the clone, the path is mounted read-only instead. A path outside the repo goes to `data/<name>` in the run folder (`name`, `name-2`, ...).
4. A path that is itself a symlink is followed: the copy holds what it leads to. Links inside a copied folder are not followed: one that leads to something in the same folder (or, for a path in the repo, in the repo) points at the copy instead, and one that leads anywhere else is left out, with a note.
5. Larger than `mount_copy_max_mb` and no cheap copy-on-write: mounted read-only instead, with a note.
6. A path that cannot be copied (a damaged database, an unreadable file) is mounted read-only with a note; the other paths are still copied.

Each run gets `ctx/data.md` listing the original path, where the agent finds it, the mode and a note, never contents.

## Known limits
- A SQLite file larger than `mount_copy_max_mb` is cloned with copy-on-write where the disk supports it, without the backup API. A program writing to it at that moment can leave the copy inconsistent.
- `ro` and `rw` show the original as it is, including links that lead out of the folder.

## Data on another machine
`data.remote` says how to get a copy of data that is not on this machine, for example over ssh. koi runs the command on your machine and gives every agent run its own copy of the result. Open the project's own file with `koi -p NAME edit config`:

```yaml
data:
  remote:
    stats:                       # name: lowercase letters, digits, "-"; at most 30 characters
      run: ssh myserver "sqlite3 -readonly /srv/app/bot.db 'select day, users from stats'" > "$KOI_DATA_DIR/stats.csv"
      every_hours: 24
      timeout_min: 15
```

| key | default | meaning |
| --- | --- | --- |
| `run` | (required) | shell command that writes files into the folder `$KOI_DATA_DIR` |
| `every_hours` | `24` | hours after which the copy is fetched again (whole number, at least 1) |
| `timeout_min` | `15` | minutes `run` may take (whole number, at least 1) |

`run` is a free command because you decide there what leaves the server: a plain copy (`scp`, `rsync`), a consistent SQLite backup, or only totals without personal data, as above. Agents see everything it writes, and the copy stays on your disk: if the data is personal, export only what agents need.

Only totals, as a CSV file:

```sh
ssh -o BatchMode=yes myserver "sqlite3 -readonly -csv -header /srv/app/bot.db 'select day, count(*) as users from visits group by day'" > "$KOI_DATA_DIR/stats.csv"
```

A whole SQLite database, consistent also while the app writes to it:

```sh
ssh -o BatchMode=yes myserver "sqlite3 /srv/app/bot.db '.backup /tmp/koi-bot.db'" && scp -o BatchMode=yes myserver:/tmp/koi-bot.db "$KOI_DATA_DIR/bot.db"
```

### When koi fetches
- The first time right after you add the source, then `every_hours` after the last try started, also after a failure. One source at a time per project, also while koi is paused. Agents never wait for a fetch: a run gets the newest good copy there is.
- The command runs with `bash -c` in the project's repo folder, without a terminal. **`ssh` must work without a prompt:** check it with `ssh -o BatchMode=yes HOST true`, and keep `BatchMode=yes` in the command so a missing key fails at once. As a service koi may not see your ssh agent (see [Deploys](deploy.md)).
- It gets koi's environment and `KOI_DATA_DIR`, but none of koi's secrets: no API keys, and nothing named in koi's own `.env` files.
- The fetch is good when the command exits 0 and wrote at least one file. In a pipe only the last command counts, so start with `set -o pipefail;` there.
- An exit code other than 0, no file, or more than `timeout_min` (koi stops the command) is a failure: the last good copy stays, and koi records the event `remote_data_error` with the end of the output. After fixing a command, `koi run job data-NAME` fetches at once.
- A fetch goes on when koi restarts; koi then picks up its result.

### Seeing and repeating a fetch
Each source is a [job](routines.md) named `data-<name>`:

```sh
koi get jobs                 # last and next fetch, last result
koi describe job data-stats  # the same with the history
koi run job data-stats       # queue a fetch now; the running koi does it
```

A failed fetch is a row in Needs you (`koi get todo`, `koi status`, the dashboard) until a fetch works or you dismiss it. No ticket waits for it. koi sends one message per new failure, not one per retry; the message leaves out the output, because that may hold your data.

```sh
koi describe todo DATA F-stats  # what failed, which copy agents use, the end of the log (koi's secrets hidden)
koi delete todo DATA F-stats    # dismiss it; a later failure shows again
```

The dashboard row has **Fetch again** and **Dismiss**; `koi get jobs` shows when each source was last fetched.

### Where the copy is
`~/.koi/state/projects/<n>/remote-data/<name>/current/`, only readable by you (mode 700); `run/fetch.log` beside it is the output of the last fetch. Removing a source from the settings deletes its folder.

Each run gets its own copy at `data/<name>` (`/work/data/<name>` in Docker), deleted when the run ends. `ctx/data.md` tells the agent the name, the place and when it was fetched, or `not fetched yet`; never the command or the server. The rules for [snapshots](#how-a-snapshot-is-made) hold, with two differences: a copy that is too large (`mount_copy_max_mb`) or cannot be copied is left out with the reason, never mounted, and a copy with an `.env` file in it is refused. It works without `runner.mounts`; an entry there with the same name as a source gets `-2` added.

### Mistakes and safety

A mistake is refused with the project, source and key, e.g. `project shop: data.remote.stats.every_hours must be a whole number of at least 1 (got 0)`. `koi -p NAME get config --place data` shows one line per source; `koi -p NAME get config data.remote` prints everything as JSON.

The commands are for your machine, with your own SSH keys and logins; agents never get those keys. So only you set them:
- A setting an agent proposes for `data.remote` is never applied.
- [kAI](kai.md) proposes the text and you add it.
- `data.remote` under `defaults:` in `config/koi.yaml` is ignored: only the project's own file counts.
- A script from the repository would run with your keys too, and agents can change it. Prefer a command that is complete in the setting.
- Never write a password or token into a command: `koi get config` shows the settings.

## In a run
Every agent run gets the data; `tool: command` stages and merge checks do not, and neither does the merge-conflict resolver. A project without `runner.mounts` and `data.remote` runs as before.

- The agent's prompt points to `ctx/data.md`.
- Snapshots are copies in the run folder (the clone, or `data/<name>`). They are deleted when the run ends (with `data/` and `repo/`), or at once if the run fails to start. Originals, also behind `ro`/`rw` links, are not touched.
- `ro` and `rw` paths appear at `data/<name>` in the run folder (`/work/data/<name>` in Docker), as `-v` binds, `ro` ones with `:ro`. Secret paths are checked again before binding. In Docker, a path with `:` cannot be bound and is left out.
- **Local runner:** there is no container, so `ro` and `rw` are symlinks to the originals and **read-only is not enforced**.
- A path that fails is left out and the run starts without it. `koi` records a `mount_copy` event per path (mode, method, seconds) and a `mount_error` event per path left out.

## Run the app with real data
koi can start the project's app inside the agent container, so the agent can look at it with `koi-shot`:

```yaml
runner:
  mounts:
    - ~/data/shop.db
  app_command: python3 app.py --port 3000   # run with `bash -lc` from the repo folder
  app_url: http://localhost:3000
```

- Before each agent run the command starts in the background; its output goes to `ctx/app.log`.
- koi waits up to 60 s for `app_url` to answer (any HTTP status). If it does not, or the app exits, the agent starts anyway and `ctx/app.log` says so. With no `app_url`, koi does not wait.
- The app and its child processes are stopped when the agent ends.
- The app is private: koi publishes no port and does not use the host network, so only that container reaches it.
- The app does not get the agent's secrets (login tokens, API keys, MCP secrets) in its environment. It runs in the same container as the agent with the same data, so this is not a security boundary.
- Its configuration comes from the repo and `runner.mounts` (`.env` files are refused, see above). The agent image needs what the app needs (`runner.image`).
- Files the app writes in the repo folder should be ignored by git.
- Docker runner only: the local runner never starts it (event `app_skipped`). `tool: command` stages, merge checks and the merge-conflict resolver do not start it either.

## `koi doctor`
Warnings (never failures). For `data.remote` (koi reads its notes and the copy, and never runs the command): the last fetch failed, a copy older than twice `every_hours`, an `ssh`, `scp` or `sftp` without `BatchMode=yes` in the command, and a copy over `mount_copy_max_mb`, which agents do not get unless the disk supports copy-on-write.

When `runner.mounts` is set: refused or missing paths, `rw` paths, snapshots over `mount_copy_max_mb`, and `slow data copies` when the median of the last 10 copies is over 30 s.
