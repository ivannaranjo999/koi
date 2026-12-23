# Deploys

**Status: settings only.** koi reads, checks and shows `commands.deploy`, but it does not run deploys yet; that comes in a later release. Until then nothing below starts by itself, and the words "koi runs" describe what the settings are for.

## Settings

Each environment is one entry under `commands.deploy` in the project's own file. Open it with `koi config edit -p NAME`:

```yaml
commands:
  deploy:
    dev:                         # name: lowercase letters, digits, "-"; at most 30 characters
      run: "ssh myserver deploy.sh dev"
      after: merge
      health: "curl -fsS https://dev.example.org >/dev/null"
      health_wait_s: 60
      timeout_min: 15
    prod:
      run: "ssh myserver deploy.sh prod"
      after: release
      health: "curl -fsS https://example.org >/dev/null"
```

| key | default | meaning |
| --- | --- | --- |
| `run` | (required) | shell command that deploys the environment |
| `after` | `manual` | `merge`: after a merge to the work branch; `release`: after a koi release; `manual`: only when you ask |
| `health` | none | shell command that checks the deployed environment; exit 0 = healthy |
| `health_wait_s` | `60` | seconds to keep trying `health` |
| `timeout_min` | `15` | minutes `run` may take |

No environments means no deploys. A name starts with a letter or digit; quote a name that is only digits. A mistake is refused with the project, environment and key, e.g. `project shop: commands.deploy.dev.after must be one of merge, release, manual (got 'push')`.

See what is set:

```sh
koi config ls -p NAME --place commands   # one line per environment: "dev: after merge: ssh myserver deploy.sh dev"
koi config get commands.deploy -p NAME   # everything, as JSON
koi doctor                               # check "deploy"
```

`koi doctor` lists the environments. It warns when an environment is set to `after: release` while `git.release` is `manual`, and when an environment has no `health`. It never runs a deploy or health command.

## Safety

The commands are meant to run on your machine, as you, with your own SSH keys and logins. So only you set them:

- An agent cannot: a setting it proposes for `commands.deploy` is never applied with one click or with `koi todo apply`.
- The dashboard shows the environments read-only and refuses to write them.
- [kAI](kai.md) proposes the text and you add it. Claude Code asks you before kAI could change a settings file.
- They are read from the project's own file only. `commands.deploy` under `defaults:` in `config/koi.yaml` is ignored.
- Never write a password or token into a command: the settings are shown in the dashboard and in `koi config ls`. Keep it on the server or in your SSH setup.
