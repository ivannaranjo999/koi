# Knowledge sources

Agents read the repo's CLAUDE.md or AGENTS.md and the [project brain](roles.md) before they work. `knowledge.sources` adds notes that live outside the repo, for example an Obsidian vault with a brief and a decision log.

```yaml
knowledge:
  sources:
    - {path: ~/vault/Sakinah, read_first: [Agent Brief.md, Decisions.md]}
    - ~/notes/style.md
```

- An entry is a path (a folder or one note) or `{path, read_first}`. `~` is your home folder; a relative path is relative to the repo.
- `read_first` lists files of that folder, relative to it (no absolute path, no `..`). The agent is told to read them before anything but the ticket. The rest of the folder is there to look things up. A single note is always read first.
- Set it in the project's config, with `koi config edit`, in the dashboard (Settings, Knowledge) or with a command that replaces the whole list:

  ```sh
  koi -p sakinah config set knowledge.sources "[{path: ~/vault/Sakinah, read_first: [Agent Brief.md, Decisions.md]}, ~/notes/style.md]"
  ```

  A running koi uses it from the next agent run. A list under `defaults:` in `koi.yaml` applies to every project without its own. Default `[]`: nothing changes.

## Copies, never the originals

Each agent run gets its own copy in its run folder, `knowledge/<name>/`, with the docker and the local runner. Agents are not given the original's path, a changed copy never reaches the original, and the copies are deleted when the run ends. Edits you make in the vault are in the next run.

What is copied:

- text notes only: `.md`, `.markdown`, `.txt`, `.canvas`;
- nothing whose name starts with a dot (`.obsidian/` can hold API keys of plugins, `.git/`, `.trash/`), no `.env` files, no links inside the source.

koi does not read the notes: a password written in a note is copied with it. Offer a folder without such notes. What agents read goes to the model provider like the rest of their context.

## Sources that are left out

A source that cannot be used is left out, the event log gets a `knowledge_error` and the run starts anyway:

- refused places: your home folder, `~/.ssh` and other credential folders, koi's config, or a folder that contains one of them (the same list as for [data](data.md));
- missing or unreadable, or without any text note;
- more than 20 MB of notes: offer a smaller folder;
- `read_first` on a single file.

A `read_first` file that does not exist is named in the prompt as not found.

The notes are information for the agent. They do not change koi's rules or an agent's permissions.

`tool: command` stages, merge checks and the merge-conflict resolver get no notes.

## `koi doctor`

Warnings (never failures), only when sources are set: a source that would be left out and why, `read_first` files not found, files that cannot be read.
