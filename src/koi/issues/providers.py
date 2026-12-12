"""Create, update, close and list issues on GitHub, Gitea/Forgejo and GitLab.

Pure stdlib REST layer: no engine, store or settings. Tokens come from the
caller (see `token_env`) and never appear in errors or logs.

Minimal token scopes:
- GitHub: fine-grained token with "Issues: read/write" (classic token:
  `public_repo` for public repos, `repo` for private ones).
- Gitea / Forgejo: `write:issue` (plus `read:repository` is not needed).
- GitLab: `api`.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass


class ProviderError(Exception):
    """HTTP or network failure. `retryable` is true for 429, 5xx and network errors."""

    def __init__(self, status: int, message: str, retryable: bool):
        super().__init__(f"{status}: {message}" if status else message)
        self.status = status
        self.message = message
        self.retryable = retryable


@dataclass
class IssueRef:
    number: int
    url: str


def _http(method: str, url: str, headers: dict | None = None, body=None,
          timeout: float = 30):
    """One JSON request. Returns (status, parsed json or None)."""
    data = None
    hdrs = {"Accept": "application/json", "User-Agent": "koi"}
    hdrs.update(headers or {})
    if body is not None:
        data = json.dumps(body).encode()
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            status = resp.status
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode("utf-8", "replace")[:300]
        except Exception:  # noqa: BLE001
            detail = ""
        try:
            msg = json.loads(detail).get("message") or detail
        except Exception:  # noqa: BLE001
            msg = detail
        raise ProviderError(e.code, str(msg) or e.reason or "HTTP error",
                            e.code == 429 or e.code >= 500) from None
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        # the reason never contains headers, so the token cannot leak here
        raise ProviderError(0, f"network error: {getattr(e, 'reason', e)}",
                            True) from None
    if not raw:
        return status, None
    try:
        return status, json.loads(raw)
    except ValueError:
        return status, None


def token_env(kind: str) -> str:
    return {"github": "GITHUB_TOKEN", "gitea": "GITEA_TOKEN",
            "gitlab": "GITLAB_TOKEN"}[kind]


def detect(remote_url: str, provider: str | None = None,
           base_url: str | None = None):
    """Return (kind, base_url, repo_path) for a git remote, or None."""
    url = (remote_url or "").strip()
    m = re.match(r"^(?:ssh://)?[\w.-]+@([^:/]+)(?::(?:\d+/)?|/)(.+)$", url) \
        if not re.match(r"^https?://", url) else None
    scheme, host, port = "https", "", ""
    if m:
        host, path = m.group(1), m.group(2)
        if url.startswith("ssh://"):
            pm = re.match(r"^ssh://[^@]+@[^:/]+(?::(\d+))?/(.+)$", url)
            if pm:
                path = pm.group(2)
    else:
        pu = urllib.parse.urlparse(url)
        if pu.scheme not in ("http", "https") or not pu.hostname:
            return None
        scheme, host = pu.scheme, pu.hostname
        port = f":{pu.port}" if pu.port else ""
        path = pu.path
    path = path.strip("/")
    if path.endswith(".git"):
        path = path[:-4]
    if not host or path.count("/") < 1 or not all(path.split("/")):
        return None
    kind = provider
    h = host.lower()
    if not kind:
        if h == "github.com":
            kind = "github"
        elif h == "gitlab.com" or "gitlab" in h:
            kind = "gitlab"
        elif any(w in h for w in ("gitea", "forgejo", "codeberg")):
            kind = "gitea"
    if kind == "forgejo":
        kind = "gitea"
    if kind not in ("github", "gitea", "gitlab"):
        return None
    base = (base_url or f"{scheme}://{host}{port}").rstrip("/")
    if kind == "github" and not base_url and h == "github.com":
        base = "https://github.com"
    return kind, base, path


class Provider:
    kind = ""

    def __init__(self, base_url: str, repo: str, token: str, timeout: float = 30):
        self.base_url = base_url.rstrip("/")
        self.repo = repo.strip("/")
        self._token = token
        self.timeout = timeout

    # -- to override --
    def _api(self) -> str:
        raise NotImplementedError

    def _headers(self) -> dict:
        raise NotImplementedError

    def create(self, title, body, labels=()) -> IssueRef:
        raise NotImplementedError

    def update(self, number, title=None, body=None, labels=None, closed=None):
        raise NotImplementedError

    def find_marker(self, marker) -> IssueRef | None:
        raise NotImplementedError

    def check(self):
        raise NotImplementedError

    def ensure_labels(self, names):
        raise NotImplementedError

    # -- shared --
    def _req(self, method, path, body=None):
        return _http(method, self._api() + path, self._headers(), body,
                     self.timeout)[1]

    def get(self, number) -> dict | None:
        try:
            return self._req("GET", f"/issues/{int(number)}")
        except ProviderError as e:
            if e.status == 404:
                return None
            raise

    def _check(self, path):
        try:
            self._req("GET", path)
        except ProviderError as e:
            if e.status in (401, 403):
                return False, f"token rejected ({e.status}): {e.message}"
            return False, str(e)
        return True, "ok"

    @staticmethod
    def _pick(items, marker, bodykey="body"):
        for it in items or []:
            if marker in (it.get(bodykey) or ""):
                return it
        return None


class GitHub(Provider):
    kind = "github"

    def _api(self):
        host = urllib.parse.urlparse(self.base_url).hostname or ""
        root = "https://api.github.com" if host == "github.com" \
            else f"{self.base_url}/api/v3"
        return f"{root}/repos/{self.repo}"

    def _headers(self):
        return {"Authorization": f"Bearer {self._token}",
                "Accept": "application/vnd.github+json"}

    def _ref(self, d):
        return IssueRef(int(d["number"]), d.get("html_url", ""))

    def create(self, title, body, labels=()):
        return self._ref(self._req("POST", "/issues", {
            "title": title, "body": body, "labels": list(labels)}))

    def update(self, number, title=None, body=None, labels=None, closed=None):
        p = {}
        if title is not None:
            p["title"] = title
        if body is not None:
            p["body"] = body
        if labels is not None:
            p["labels"] = list(labels)
        if closed is not None:
            p["state"] = "closed" if closed else "open"
        self._req("PATCH", f"/issues/{int(number)}", p)

    def find_marker(self, marker):
        q = urllib.parse.urlencode({"q": f'"{marker}" repo:{self.repo} in:body is:issue'})
        _, d = _http("GET", self._api().split("/repos/")[0] + f"/search/issues?{q}",
                     self._headers(), None, self.timeout)
        it = self._pick((d or {}).get("items"), marker)
        return self._ref(it) if it else None

    def check(self):
        return self._check("")

    def ensure_labels(self, names):
        for n in names:
            try:
                self._req("POST", "/labels", {"name": n})
            except ProviderError as e:
                if e.status != 422:  # already exists
                    raise


class Gitea(Provider):
    kind = "gitea"

    def _api(self):
        return f"{self.base_url}/api/v1/repos/{self.repo}"

    def _headers(self):
        return {"Authorization": f"token {self._token}"}

    def _ref(self, d):
        return IssueRef(int(d["number"]), d.get("html_url", ""))

    def _label_ids(self, names):
        have = {}
        page = 1
        while True:
            items = self._req("GET", f"/labels?limit=50&page={page}") or []
            have.update({l["name"]: l["id"] for l in items})
            if len(items) < 50:
                break
            page += 1
        return [have[n] for n in names if n in have]

    def create(self, title, body, labels=()):
        p = {"title": title, "body": body}
        if labels:
            p["labels"] = self._label_ids(labels)
        return self._ref(self._req("POST", "/issues", p))

    def update(self, number, title=None, body=None, labels=None, closed=None):
        p = {}
        if title is not None:
            p["title"] = title
        if body is not None:
            p["body"] = body
        if closed is not None:
            p["state"] = "closed" if closed else "open"
        if p:
            self._req("PATCH", f"/issues/{int(number)}", p)
        if labels is not None:
            self._req("PUT", f"/issues/{int(number)}/labels",
                      {"labels": self._label_ids(labels)})

    def find_marker(self, marker):
        q = urllib.parse.urlencode({"type": "issues", "state": "all", "q": marker})
        it = self._pick(self._req("GET", f"/issues?{q}"), marker)
        return self._ref(it) if it else None

    def check(self):
        return self._check("/labels?limit=1")

    def ensure_labels(self, names):
        have = {l for l in self._existing()}
        for n in names:
            if n in have:
                continue
            try:
                self._req("POST", "/labels", {"name": n, "color": "#5b8def"})
            except ProviderError as e:
                if e.status not in (409, 422):
                    raise

    def _existing(self):
        out, page = [], 1
        while True:
            items = self._req("GET", f"/labels?limit=50&page={page}") or []
            out += [l["name"] for l in items]
            if len(items) < 50:
                return out
            page += 1


class GitLab(Provider):
    kind = "gitlab"

    def _api(self):
        return (f"{self.base_url}/api/v4/projects/"
                f"{urllib.parse.quote(self.repo, safe='')}")

    def _headers(self):
        return {"PRIVATE-TOKEN": self._token}

    def _ref(self, d):
        return IssueRef(int(d["iid"]), d.get("web_url", ""))

    def create(self, title, body, labels=()):
        return self._ref(self._req("POST", "/issues", {
            "title": title, "description": body, "labels": ",".join(labels)}))

    def update(self, number, title=None, body=None, labels=None, closed=None):
        p = {}
        if title is not None:
            p["title"] = title
        if body is not None:
            p["description"] = body
        if labels is not None:
            p["labels"] = ",".join(labels)
        if closed is not None:
            p["state_event"] = "close" if closed else "reopen"
        self._req("PUT", f"/issues/{int(number)}", p)

    def find_marker(self, marker):
        q = urllib.parse.urlencode({"search": marker, "in": "description",
                                    "state": "all"})
        it = self._pick(self._req("GET", f"/issues?{q}"), marker, "description")
        return self._ref(it) if it else None

    def check(self):
        return self._check("/issues?per_page=1")

    def ensure_labels(self, names):
        for n in names:
            try:
                self._req("POST", "/labels", {"name": n, "color": "#5b8def"})
            except ProviderError as e:
                if e.status != 409:  # already exists
                    raise


PROVIDERS = {"github": GitHub, "gitea": Gitea, "gitlab": GitLab}


def make(kind: str, base_url: str, repo: str, token: str) -> Provider:
    return PROVIDERS[kind](base_url, repo, token)
