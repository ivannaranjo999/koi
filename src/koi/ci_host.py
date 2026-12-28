"""Read test results from a project's git host: the only module that talks to it for that (T-591).

A host has `name`, `runs(sha="")` (the newest test runs, or those of one commit) and `failure(run)` (what a failed run
says about itself). To support another host, add a class with these and return it from `host_for`.
Read only. No key is ever part of a message here.
"""

from __future__ import annotations

import datetime as dt
import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from koi import gitremote, sweep

TIMEOUT_S = 15
PER_PAGE = 50
LOG_MAX = 20_000_000  # bytes of one job log koi reads at most
TESTS_MAX = 20
_STATES = {"success": "passed", "neutral": "passed", "failure": "failed", "timed_out": "failed",
           "startup_failure": "failed"}  # everything else (cancelled, skipped, stale, ...) says nothing about the tests


class HostError(RuntimeError):
    """`kind`: `access` (no right to read), `limit` (too many requests, `retry_at` says until when) or `other`."""

    def __init__(self, kind: str, text: str, retry_at: dt.datetime | None = None):
        super().__init__(text)
        self.kind, self.retry_at = kind, retry_at


@dataclass
class Run:
    id: int
    sha: str
    ref: str  # branch or tag
    workflow: str  # path of the workflow file in the repo
    state: str  # running | passed | failed | ignored
    url: str = ""
    created: str = ""


@dataclass
class Failure:
    job: str = ""
    step: str = ""
    url: str = ""
    tests: list[str] = field(default_factory=list)


def line(text, most: int = 200) -> str:
    """Text of the host as one short line without markup, for messages and tickets."""
    return " ".join(str(text or "").replace("`", "'").split())[:most]


class _SameHostAuth(urllib.request.HTTPRedirectHandler):
    """A redirect to another host (job logs) must not carry the key."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urllib.parse.urlsplit(newurl).netloc != urllib.parse.urlsplit(req.full_url).netloc:
            new.remove_header("Authorization")
        return new


def _open(req: urllib.request.Request, most: int) -> bytes:
    with urllib.request.build_opener(_SameHostAuth).open(req, timeout=TIMEOUT_S) as resp:
        return resp.read(most)


def _limit(e: urllib.error.HTTPError, body: str) -> HostError | None:
    """The error as a reached request limit, or None when it is something else."""
    now, h = dt.datetime.now(dt.timezone.utc), e.headers or {}
    if e.code not in (403, 429):
        return None
    try:
        if h.get("Retry-After"):
            return HostError("limit", "request limit reached", now + dt.timedelta(seconds=int(h["Retry-After"])))
        if h.get("X-RateLimit-Remaining") == "0":
            return HostError("limit", "request limit reached",
                             dt.datetime.fromtimestamp(int(h.get("X-RateLimit-Reset") or 0), dt.timezone.utc))
    except (ValueError, OverflowError, OSError):
        pass
    if e.code == 429 or "rate limit" in body.lower():
        return HostError("limit", "request limit reached", now + dt.timedelta(hours=1))
    return None


class GitHub:
    name = "GitHub"

    def __init__(self, slug: str, token: str | None = None):
        self.slug, self.token = slug, token

    def _request(self, path: str, token: str | None, most: int) -> bytes:
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "koi"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return _open(urllib.request.Request(f"https://api.github.com/repos/{self.slug}/{path}", headers=headers), most)

    def _get(self, path: str, most: int = 50_000_000) -> bytes:
        """With the project's key first; a key without the right must not hide what a public repository shows anyone."""
        refused = 0
        for token in ([self.token] if self.token else []) + [None]:
            try:
                return self._request(path, token, most)
            except urllib.error.HTTPError as e:
                limit = _limit(e, e.read(2000).decode(errors="replace"))
                if limit:
                    raise limit from None
                if e.code not in (401, 403, 404):
                    raise HostError("other", f"{self.name} answered {e.code}") from None
                refused = e.code
            except (OSError, ValueError) as e:
                raise HostError("other", f"no answer from {self.name} ({type(e).__name__})") from None
        raise HostError("access", f"{self.name} refused to show the test results ({refused})")

    def _json(self, path: str):
        try:
            return json.loads(self._get(path))
        except ValueError:
            raise HostError("other", f"{self.name} sent an answer koi cannot read") from None

    def runs(self, sha: str = "") -> list[Run]:
        query = {"event": "push", "per_page": PER_PAGE, "exclude_pull_requests": "true", **({"head_sha": sha} if sha else {})}
        found = self._json("actions/runs?" + urllib.parse.urlencode(query)).get("workflow_runs") or []
        return [Run(r["id"], r.get("head_sha") or "", r.get("head_branch") or "",
                    str(r.get("path") or "").split("@")[0],
                    _STATES.get(r.get("conclusion"), "ignored") if r.get("status") == "completed" else "running",
                    self._url(r.get("html_url")), str(r.get("created_at") or "")) for r in found]

    @staticmethod
    def _url(url) -> str:
        return str(url) if str(url or "").startswith("https://github.com/") else ""

    def failure(self, run: Run) -> Failure:
        """The first failed job and step of a run; the failed tests when an annotation or (with a key) the log names them."""
        jobs = self._json(f"actions/runs/{run.id}/jobs?per_page=100").get("jobs") or []
        job = next((j for j in jobs if _STATES.get(j.get("conclusion")) == "failed"), None)
        if job is None:
            return Failure(url=run.url)
        step = next((s for s in job.get("steps") or [] if _STATES.get(s.get("conclusion")) == "failed"), {})
        out = Failure(line(job.get("name")), line(step.get("name")), self._url(job.get("html_url")) or run.url)
        try:
            out.tests = self._tests(job["id"])
        except HostError:
            pass  # the job and step are enough
        return out

    def _tests(self, job_id: int) -> list[str]:
        notes = self._json(f"check-runs/{job_id}/annotations?per_page=50")
        text = "\n".join(f"{n.get('title') or ''}\n{n.get('message') or ''}" for n in notes if isinstance(n, dict))
        ids = sweep.parse_failures(text, 0)
        if not ids and self.token:  # GitHub shows logs only to a key
            log = self._get(f"actions/jobs/{job_id}/logs", LOG_MAX).decode(errors="replace")
            ids = sweep.parse_failures("\n".join(x.partition("Z ")[2] or x for x in log.splitlines()), 0)
        return [line(i) for i in ids[:TESTS_MAX]]


def host_for(repo: Path, remote: str, token: str | None) -> GitHub | None:
    """The host of the project's remote, or None when koi cannot read results there (or there is no remote)."""
    slug = gitremote.github_slug(repo, remote)
    return GitHub(slug, token) if slug else None
