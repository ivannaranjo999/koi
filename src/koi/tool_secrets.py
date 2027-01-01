"""The secrets an install step of a project tool gets (`secrets:` of `koi.project_tools`).

Docker mounts each one as a file for that step only (BuildKit). The value is only in the environment of the `docker build`
process: never in the Dockerfile, the build context, the command line or an error, and `Hidden` takes it out of
everything Docker says. Every problem is a RuntimeError with one sentence that names the secret, never its value."""
from __future__ import annotations

import base64
import os
import subprocess
import sys
import threading
from urllib.parse import quote

from koi import config_secrets, paths
from koi.deploy_process import redact

MIN_LENGTH = 4  # `redact` leaves shorter values readable
_ENV = "KOI_TOOL_SECRET_"  # not the plain name: a secret called PATH or DOCKER_HOST must not steer the docker command


def values(project: str, names: list[str]) -> dict[str, str]:
    """{name: value} from koi's `.env` files."""
    found = config_secrets.from_files(project, names)
    lacking = [n for n in names if n not in found]
    if lacking:
        raise RuntimeError(f"the project tools need the secret{'s' if len(lacking) > 1 else ''} {', '.join(lacking)}: add "
                           f"{lacking[0]}=... to {paths.project_env(project)} (or {paths.secrets_env()} for all projects)")
    if short := next((n for n in names if len(found[n]) < MIN_LENGTH), None):
        raise RuntimeError(f"the secret {short} is shorter than {MIN_LENGTH} characters: koi could not hide it in Docker's output")
    return found


def options(secrets: dict[str, str]) -> list[str]:
    """For `docker build`: names only."""
    return [part for name in secrets for part in ("--secret", f"id={name},env={_ENV}{name}")]


def environment(secrets: dict[str, str]) -> dict[str, str]:
    """The environment of the `docker build` that mounts files or secrets; only BuildKit can."""
    return {**os.environ, "DOCKER_BUILDKIT": "1", **{_ENV + name: value for name, value in secrets.items()}}


class Hidden:
    """`run` whose output never shows one of `secrets`, also not as base64 or as part of an address."""

    def __init__(self, run, secrets: dict[str, str]):
        self._run = run
        self._hide = tuple(form for v in secrets.values()
                           for form in (v, quote(v, safe=""), base64.b64encode(v.encode()).decode().rstrip("=")))

    def clean(self, text: str | None) -> str | None:
        return redact(text, self._hide) if text else text

    def __call__(self, cmd: list[str], **kw) -> subprocess.CompletedProcess:
        p = self._run(cmd, **kw)
        return subprocess.CompletedProcess(cmd, p.returncode, self.clean(p.stdout), self.clean(p.stderr))

    def live(self, cmd: list[str], **kw) -> subprocess.CompletedProcess:
        """The same for output that goes to the terminal: each line is shown as it comes."""
        out, into = os.pipe()

        def show() -> None:
            with os.fdopen(out, encoding="utf-8", errors="replace") as lines:
                for line in lines:
                    encoding = sys.stdout.encoding or "utf-8"  # an unprintable sign must not end this thread
                    sys.stdout.write(self.clean(line).encode(encoding, "replace").decode(encoding))
                    sys.stdout.flush()

        reader = threading.Thread(target=show, daemon=True)
        reader.start()
        try:
            return self(cmd, stdout=into, stderr=subprocess.STDOUT, **kw)
        finally:
            os.close(into)
            reader.join(5)  # a process Docker left behind may keep the other end open
