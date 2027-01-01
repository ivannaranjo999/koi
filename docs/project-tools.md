# Project tools

A project can declare any program its agents need: koi has no list of allowed tools. A **project tool** is not the AI tool (`koi set tool`).

```sh
koi set project-tool jq "install=apt-get update && apt-get install -y jq" "check=jq --version" "note=Use jq to read JSON"
koi set project-tool mytool \
  "install=curl -fsSLo /usr/local/bin/mytool https://example.com/mytool" \
  'install=echo "<sha256>  /usr/local/bin/mytool" | sha256sum -c' \
  "install=chmod +x /usr/local/bin/mytool" \
  "check=mytool --version"
koi get project-tools
koi describe project-tool jq
koi delete project-tool jq
```

- `install`: shell lines, run as root in the image build, in order. Each line is a `RUN` of its own: a `cd` or a variable does not reach the next line, and the build stops at the first line that fails. Repeat `install=` for more lines; giving any replaces all old ones.
- `check`: a command that succeeds (exit code 0) when the tool works. koi runs it in the new image as the user agents have, without network, for at most 50 seconds.
- `note`: one optional line for agents (`note=` removes it).
- `files`, `secrets`: for tools that are not public, see below.
- `set` on a declared tool changes only what you give.

**The tool is not in the agents' image until you run `koi run image --for-project`.** It shows every line and builds only after your yes; see [an agent image with the project's versions and tools](getting-started.md#an-agent-image-with-the-projects-versions). After you change or delete a tool, run it again.

They are stored as the key `project_tools` (a list of `{name, install, check, note, files, secrets}`; the last three are optional) in `~/.koi/config/projects/<project>.yaml`. Only that file counts: `project_tools` under `defaults:` in `koi.yaml` is ignored. koi shows the lines as they are, so never put a secret in them; name it in `secrets`. Comments inside the `project_tools:` block are lost when koi rewrites it. A name has lower case letters, digits, `.`, `_` and `-`; a project has at most 20 tools of at most 30 install lines each.

## Tools that are not public

```sh
koi set project-tool inhouse files=~/tools/inhouse "install=sh /koi-files/inhouse/install.sh" "check=inhouse --version"
koi set project-tool private secrets=ACME_TOKEN \
  'install=curl -fsSL -H "Authorization: Bearer $(cat /run/secrets/ACME_TOKEN)" -o /usr/local/bin/private https://acme.example/private' \
  "install=chmod +x /usr/local/bin/private" "check=private --version"
```

**Your own files.** `files` is a file or folder on this machine (repeat `files=` for more, `files=` alone removes them). A relative path starts at the repository.

- The install lines find it under its own name in `/koi-files`, read-only. Only what a line copies or installs is in the image.
- `koi run image --for-project` copies the files to `~/.koi/projects/<n>/agent-image/files/` after your yes. Rebuilds use this copy, so the original may change or go. When a file changed, the next `koi run image --for-project` shows the tool and asks again.
- Everyone who can read `~/.koi` can read the copy; kAI can too, and it is in the [backups](storage.md#backups).
- koi refuses the places it also refuses as [data for agents](data.md) (such as `~/.ssh` and koi's own settings), `.env` files, links that lead out of the folder, and more than 5000 files or 100 MB for one tool.

**Secrets.** `secrets` is a name in capital letters (repeat for more, `secrets=` alone removes them). Put the value as `ACME_TOKEN=...` in `~/.koi/config/projects/<project>.env` or `~/.koi/config/secrets.env`; the project's file wins. koi does not take it from your shell, because rebuilds run without it. Without a value koi says so and builds nothing.

- Every install line of this tool, and nothing else, can read it in `/run/secrets/NAME`. The check never gets it, and neither do agents.
- The value is not in the Dockerfile, the build folder, the command line or koi's hash, and koi replaces it with `***` in Docker's output and in errors.
- **What an install line writes to disk stays in the image**, where agents can read it. `npm config set //registry/:_authToken ...`, `git clone https://TOKEN@...` and `pip config set` all save the secret: pass it for one command, or delete the file in the same line.
- A new value alone installs nothing again. When the Dockerfile was changed since the last build, automatic rebuilds do not hand out secrets: run the command and say yes.

Both need Docker with BuildKit (`docker buildx version` answers).

Out of scope: tools that need a graphics card, a licence login, macOS or Windows.
