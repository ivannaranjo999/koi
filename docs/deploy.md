# Deploys

koi can deploy your project after a merge or a release: it runs your command on your machine, checks the result and tells you when something went wrong. No AI takes part.

## Settings

Each environment is one entry under `commands.deploy` in the project's own file. Open it with `koi -p NAME config edit`:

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
koi -p NAME config ls --place commands   # one line per environment: "dev: after merge: ssh myserver deploy.sh dev"
koi -p NAME config get commands.deploy   # everything, as JSON
koi -p NAME doctor                       # check "deploy"
```

`koi doctor` lists the environments. It warns when an environment is set to `after: release` while `git.release` is `manual`, and when an environment has no `health`. It never runs a deploy or health command.

## When a deploy starts

While `koi up` runs, it compares the newest commit or release with the last one it handled:

- `after: merge`: a new commit on the work branch (`git.work_branch`). It does not matter how it got there: a merge by koi, a merge by hand and **a push by a person all count**, and so does the commit of a release. koi sees a push at its next fetch (`limits.remote_sync_minutes`).
- `after: release`: a new highest `vX.Y.Z` tag, by koi or by a person. It waits until a running release is published. If koi died while it published one, it first finds out whether that release got out: a tag that was never published is removed and not deployed, and while the remote cannot be reached the deploy waits (see [Merging](merging.md)). A deleted tag never brings back an older release.
- `after: manual`: only when you ask (`koi job run deploy-<env>`).

**First run.** A new environment, or one whose `after` you changed, does not deploy what is already there. It starts with the next merge or release. An environment you removed and added again counts as new.

One deploy runs at a time per project. Commits that arrive meanwhile lead to one more deploy, of the newest commit. Pausing koi does not hold deploys back, just as it does not hold back merges; to stop them set `after: manual`. Commits that arrived while koi was not running are deployed when it starts.

## See and retry deploys

Each environment is a job named `deploy-<env>`. There is no `koi deploy` command.

```sh
koi job ls                    # every environment with its last result
koi job show deploy-dev       # details and history
koi job run deploy-dev        # deploy the newest commit (or release) again
```

`job run` only queues the request: the running `koi up` starts it within seconds, or when koi next starts. It is refused while a deploy of that environment runs or waits, and it does not wait for agents. For an `after: release` environment it asks y/N in a terminal (`--yes` skips the question; without a terminal it does not ask). It does not work inside kAI's container.

A failed deploy is also an item of Needs you (ticket `DEPLOY`), listed by `koi todo` and `koi status`:

```sh
koi todo show DEPLOY dev      # commit, times and the end of the output
koi todo done DEPLOY dev      # dismiss it without deploying
```

It disappears when a later deploy of that environment succeeds.

## What runs, and where

`run` and `health` run with `bash -c` on your machine, also with `runner.kind: docker`, in a fresh checkout of the deployed commit (removed afterwards; without git submodules, tags and files that are not in git). They get koi's own environment without koi's secrets (API keys and tokens such as `GITHUB_TOKEN`), and:

| variable | value |
| --- | --- |
| `KOI_ENV` | name of the environment |
| `KOI_SHA` | full commit id |
| `KOI_TAG` | the release tag, only with `after: release` |

- **`ssh` must work without a prompt.** Nobody can type a password or accept a host key. Check it with `ssh -o BatchMode=yes HOST true`. When koi runs as a service it may not see your ssh agent (`SSH_AUTH_SOCK`): use a key without a passphrase that may do only this, or set the agent up for the service.
- `health` is repeated about every 5 seconds until it exits 0 or `health_wait_s` is over.
- The output is kept in `~/.koi/state/projects/NAME/deploys/<env>/<time>/`, the newest 20 per environment.

## When it fails

You get one message with the environment, the commit or tag and the last lines of the output (`koi logs --events`). Telegram gets it short: the environment, what failed and the command to try again, without the output. koi never tries the same commit again by itself; the next merge or release deploys as usual.

| result | meaning |
| --- | --- |
| `exit code N` | `run` failed |
| `timed out after N min` | `run` took longer than `timeout_min`; koi ended it and everything it started |
| `deployed, but the health check failed` | `run` worked, `health` did not pass in time |
| `interrupted` | the machine or koi's service restarted, or the process was killed; the deploy may be half done |
| `could not start` | for example no disk space |

A restart of koi itself after an update does not stop a deploy: the new koi goes on with it. The same goes for `koi down`; the result is read at the next `koi up`. Only stopping the systemd service also ends the deploy (`interrupted`). A successful deploy is only noted in the event log.

## Safety

The commands run on your machine, as you, with your own SSH keys and logins.

**A script from the repository runs with your keys too.** With `run: "./deploy.sh"` whoever can change that file, agents included, decides what runs as you after the next merge. Prefer a command that starts a script on the server, or review changes to the script before they are merged.

Only you set the commands:

- An agent cannot: a setting it proposes for `commands.deploy` is never applied with one click or with `koi todo apply`.
- The dashboard cannot change the environments.
- [kAI](kai.md) proposes the text and you add it. Claude Code asks you before kAI could change a settings file.
- They are read from the project's own file only. `commands.deploy` under `defaults:` in `config/koi.yaml` is ignored.
- Never write a password or token into a command: `koi config ls` shows the settings. Keep it on the server or in your SSH setup.

In the dashboard a failed deploy is listed under **Needs you** with **Try again** and **Dismiss** ([dashboard](dashboard.md)).
