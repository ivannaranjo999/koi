"""The project's own app, started inside the agent container before the agent (`runner.app_command`).

Nothing is published: the app is reachable only in the container's network namespace. Only the Docker runner starts it.
"""

from __future__ import annotations

import shlex
from typing import Callable

WAIT_S = 60


def for_run(runner_cfg, tool: str, store_event: Callable[[str, str], None]) -> tuple[str, str]:
    """(app_command, app_url) for one run's RunSpec; ("", "") when no app is started."""
    command = (runner_cfg.app_command or "").strip()
    if not command or tool == "command":
        return "", ""
    if runner_cfg.kind != "docker":
        store_event("app_skipped", "app not started: runner.app_command needs the docker runner")
        return "", ""
    return command, (runner_cfg.app_url or "").strip()


def script(command: str, url: str, root: str, secret_env: list[str]) -> str:
    """run.sh lines: start the app in its own process group without the agent's secrets, wait until `url`
    answers (any HTTP status), and stop the whole group when the script exits."""
    q = shlex.quote
    log = q(root + "/ctx/app.log")
    unset = "".join(f"-u {q(name)} " for name in secret_env)
    lines = f"""set -m  # the app gets its own process group
env {unset}nohup bash -lc {q(command)} > {log} 2>&1 < /dev/null &
koi_app=$!
set +m
koi_stop_app() {{
  kill -TERM -- "-$koi_app" 2>/dev/null || return 0
  for _ in 1 2 3 4 5; do sleep 1; kill -0 -- "-$koi_app" 2>/dev/null || return 0; done
  kill -KILL -- "-$koi_app" 2>/dev/null
}}
trap koi_stop_app EXIT
"""
    if url:
        lines += f"""koi_until=$((SECONDS + {WAIT_S}))
until curl -s -o /dev/null --noproxy '*' --max-time 2 {q(url)}; do
  if [ "$SECONDS" -ge "$koi_until" ] || ! kill -0 -- "-$koi_app" 2>/dev/null; then
    echo {q(f"koi: the app did not answer at {url}; the agent starts anyway")} >> {log}
    break
  fi
  sleep 1
done
"""
    return lines
