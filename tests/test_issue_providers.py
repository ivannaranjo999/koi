"""Issue providers against a fake http.server on 127.0.0.1 (no real network)."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs

import pytest

from koi.issues import providers as P


class Fake:
    def __init__(self):
        self.issues, self.labels, self.log = [], [], []
        self.force = None  # status to answer for everything

    def handler(self):
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _do(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n)) if n else None
                u = urlparse(self.path)
                fake.log.append((self.command, u.path, dict(self.headers), body))
                if fake.force:
                    self.send_response(fake.force)
                    self.end_headers()
                    self.wfile.write(b'{"message": "boom"}')
                    return
                st, out = fake.route(self.command, u.path, parse_qs(u.query), body)
                self.send_response(st)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(out).encode())

            do_GET = do_POST = do_PATCH = do_PUT = _do

        return H


class GHFake(Fake):
    def route(self, m, path, q, body):
        if path.startswith("/api/v3/search/issues"):
            return 200, {"items": self.issues}
        path = path.removeprefix("/api/v3/repos/o/r")
        if m == "GET" and path == "":
            return 200, {"id": 1}
        if m == "POST" and path == "/labels":
            if body["name"] in self.labels:
                return 422, {"message": "exists"}
            self.labels.append(body["name"])
            return 201, body
        if m == "POST" and path == "/issues":
            d = {"number": len(self.issues) + 1, "html_url": "http://x/1", "state": "open", **body}
            self.issues.append(d)
            return 201, d
        i = int(path.split("/")[-1])
        if i > len(self.issues):
            return 404, {"message": "nf"}
        if m == "PATCH":
            self.issues[i - 1].update(body)
        return 200, self.issues[i - 1]


class GiteaFake(Fake):
    def route(self, m, path, q, body):
        path = path.removeprefix("/api/v1/repos/o/r")
        if path == "/labels":
            if m == "POST":
                self.labels.append({"name": body["name"], "id": len(self.labels) + 10})
                return 201, self.labels[-1]
            return 200, self.labels
        if path == "/issues" and m == "POST":
            d = {"number": len(self.issues) + 1, "html_url": "http://x/1", **body}
            self.issues.append(d)
            return 201, d
        if path == "/issues":
            return 200, self.issues
        parts = path.split("/")
        i = int(parts[2])
        if i > len(self.issues):
            return 404, {}
        if len(parts) > 3:
            self.issues[i - 1]["labels"] = body["labels"]
            return 200, []
        if m == "PATCH":
            self.issues[i - 1].update(body)
        return 200, self.issues[i - 1]


class GLFake(Fake):
    def route(self, m, path, q, body):
        path = path.removeprefix("/api/v4/projects/g%2Fsub%2Fr")
        if path == "/labels" and m == "POST":
            if body["name"] in self.labels:
                return 409, {"message": "exists"}
            self.labels.append(body["name"])
            return 201, body
        if path == "/issues" and m == "POST":
            d = {"iid": len(self.issues) + 1, "web_url": "http://x/1",
                 "description": body["description"], **body}
            self.issues.append(d)
            return 201, d
        if path == "/issues":
            return 200, self.issues
        i = int(path.split("/")[-1])
        if i > len(self.issues):
            return 404, {}
        if m == "PUT":
            self.issues[i - 1].update(body)
        return 200, self.issues[i - 1]


@pytest.fixture
def serve():
    servers = []

    def start(fake):
        s = HTTPServer(("127.0.0.1", 0), fake.handler())
        threading.Thread(target=s.serve_forever, daemon=True).start()
        servers.append(s)
        return f"http://127.0.0.1:{s.server_port}"

    yield start
    for s in servers:
        s.shutdown()
        s.server_close()


def _cases(serve):
    gh, gt, gl = GHFake(), GiteaFake(), GLFake()
    return [
        (gh, P.GitHub(serve(gh), "o/r", "SECRET")),
        (gt, P.Gitea(serve(gt), "o/r", "SECRET")),
        (gl, P.GitLab(serve(gl), "g/sub/r", "SECRET")),
    ]


def test_lifecycle_all_providers(serve):
    for fake, p in _cases(serve):
        assert p.check() == (True, "ok")
        p.ensure_labels(["koi"])
        p.ensure_labels(["koi"])  # already exists is fine
        ref = p.create("t", "body <!-- koi:abc -->", ["koi"])
        assert ref.number == 1 and ref.url
        assert p.find_marker("koi:abc").number == 1
        assert p.find_marker("koi:zzz") is None
        p.update(1, title="t2", labels=["koi"], closed=True)
        p.update(1, closed=False)
        assert p.get(1) is not None
        assert p.get(99) is None
        assert any("SECRET" in str(h) for _, _, h, _ in fake.log)


def test_provider_specifics(serve):
    cases = _cases(serve)
    (gh, g1), (gt, g2), (gl, g3) = cases
    g1.create("t", "b", ["a"]); g1.update(1, closed=True)
    assert gh.issues[0]["state"] == "closed"
    assert gh.log[0][2]["Authorization"] == "Bearer SECRET"
    g2.ensure_labels(["a"]); g2.create("t", "b", ["a"])
    assert gt.issues[0]["labels"] == [10]
    assert gt.log[0][2]["Authorization"] == "token SECRET"
    g3.create("t", "b", ["a", "b"]); g3.update(1, closed=True)
    assert gl.issues[0]["labels"] == "a,b"
    assert gl.issues[0]["state_event"] == "close"
    assert gl.log[0][2]["Private-Token"] == "SECRET"
    g3.update(1, closed=False)
    assert gl.issues[0]["state_event"] == "reopen"


@pytest.mark.parametrize("status,retry", [(429, True), (500, True), (503, True),
                                          (401, False), (404, False), (422, False)])
def test_error_classification(serve, status, retry):
    f = GHFake()
    f.force = status
    p = P.GitHub(serve(f), "o/r", "SECRET")
    with pytest.raises(P.ProviderError) as e:
        p.create("t", "b")
    assert e.value.retryable is retry and e.value.status == status
    assert "SECRET" not in str(e.value)
    ok, msg = p.check()
    assert not ok and "SECRET" not in msg


def test_network_error_retryable_no_token():
    p = P.GitHub("http://127.0.0.1:1", "o/r", "SECRET", timeout=2)
    with pytest.raises(P.ProviderError) as e:
        p.create("t", "b")
    assert e.value.retryable and "SECRET" not in str(e.value)


@pytest.mark.parametrize("url,kw,want", [
    ("https://github.com/o/r.git", {}, ("github", "https://github.com", "o/r")),
    ("git@github.com:o/r.git", {}, ("github", "https://github.com", "o/r")),
    ("https://gitlab.com/g/sub/r", {}, ("gitlab", "https://gitlab.com", "g/sub/r")),
    ("git@gitlab.example.org:g/sub/r.git", {}, ("gitlab", "https://gitlab.example.org", "g/sub/r")),
    ("https://codeberg.org/o/r.git", {}, ("gitea", "https://codeberg.org", "o/r")),
    ("https://git.example.com:3000/o/r.git", {"provider": "gitea"},
     ("gitea", "https://git.example.com:3000", "o/r")),
    ("ssh://git@gitea.local:2222/o/r.git", {}, ("gitea", "https://gitea.local", "o/r")),
    ("https://ghe.corp.com/o/r", {"provider": "github", "base_url": "https://ghe.corp.com/"},
     ("github", "https://ghe.corp.com", "o/r")),
    ("https://forgejo.me/o/r", {"provider": "forgejo"}, ("gitea", "https://forgejo.me", "o/r")),
])
def test_detect(url, kw, want):
    assert P.detect(url, **kw) == want


def test_detect_unknown_and_bad():
    assert P.detect("https://git.example.com/o/r") is None
    assert P.detect("not a url") is None
    assert P.detect("https://github.com/onlyowner") is None


def test_token_env():
    assert [P.token_env(k) for k in ("github", "gitea", "gitlab")] == [
        "GITHUB_TOKEN", "GITEA_TOKEN", "GITLAB_TOKEN"]


def test_github_enterprise_api_root():
    p = P.GitHub("https://ghe.corp.com", "o/r", "t")
    assert p._api() == "https://ghe.corp.com/api/v3/repos/o/r"
    assert P.GitHub("https://github.com", "o/r", "t")._api() == "https://api.github.com/repos/o/r"
