# Real data for agents

`runner.mounts` lists data an agent may use (a database, a folder of samples). Unset means "not decided yet"; `[]` means "no data".

```yaml
runner:
  mounts:
    - ~/data/shop.db                     # snapshot (default)
    - {path: ~/data/photos, mode: ro}    # the original, read-only
    - {path: scratch, mode: rw}          # needs runner.mounts_rw: true
  mount_copy_max_mb: 500
```

Relative paths are relative to the project repo; `~` is your home.

## Modes
- `snapshot` (default): each run gets its own copy; the original is never touched and changes are lost.
- `ro`: the original, read-only.
- `rw`: the original, writable. Only with `runner.mounts_rw: true` in the project's own config (it cannot be set machine-wide, and a hand-written `defaults:` entry is ignored); otherwise it becomes `ro`.

## Detection at `koi init`
`koi init` (and `koi project add`) looks for data the project uses, without AI (`src/koi/datadetect.py`):
- untracked and ignored files: SQLite files (`*.db`, `*.sqlite`, `*.sqlite3`, checked by their header) and folders named `data`, `var`, `instance`, `storage`, `uploads` or `media` (at most 2000 files looked at);
- strings in tracked `*.py`, `*.js`, `*.ts`, `*.toml`, `*.yaml`, `*.yml`, `*.json` and `*.ini` files (at most 300 files of up to 200 KB): `sqlite:///...`, `file:....db`, bind volumes in `docker-compose*.yml`, and absolute paths that exist on this machine.

It prints a numbered list with size and why (`file:line`, never the line itself), all checked. Enter keeps all, `1 3` keeps only those, `none` saves `[]`. `--yes` saves the whole list without asking. Without a terminal and without `--yes` nothing is saved, so the question stays open. When nothing is found, nothing is asked or saved.

Never proposed, besides the list below: `.env*` files (never even read), the repo itself or a folder above it, paths git tracks completely, dependency and build folders (`node_modules`, `.venv`, `vendor`, `dist`, ...), system folders (`/usr`, `/etc`, ...), top-level folders such as `/tmp`, koi's own folder, and a path inside an already proposed folder.

## What is never offered
`~/.ssh`, `~/.gnupg`, `~/.claude`, `~/.aws`, `~/.config/gcloud`, `~/.azure`, `~/.kube`, `~/.docker`, browser profiles, koi's `config/` folder, any `.env` / `*.env` file, any `docker.sock`, your whole home folder and `/`. A path that contains one of these is refused too, with the reason: `~`, or a folder with an `.env` file or a `docker.sock` anywhere inside (the reason names the file). A folder koi cannot read completely is refused. Paths missing on this machine are skipped.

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

This page describes the core (`src/koi/mounts.py`); runner wiring comes with a later ticket.
