"""Reading test results from GitHub, with a fake network (T-591)."""
import datetime as dt
import io
import json
import urllib.error

import pytest

from koi import ci_host
from koi.ci_host import GitHub, HostError, Run

RUN = {"id": 7, "head_sha": "a" * 40, "head_branch": "dev", "path": ".github/workflows/ci.yml@refs/heads/dev",
       "status": "completed", "conclusion": "failure", "html_url": "https://github.com/o/r/actions/runs/7",
       "created_at": "2026-12-28T10:00:00Z"}
JOBS = {"jobs": [{"id": 1, "name": "lint", "conclusion": "success"},
                 {"id": 2, "name": "py `3.11`", "conclusion": "failure", "html_url": "https://github.com/o/r/job/2",
                  "steps": [{"name": "Setup", "conclusion": "success"}, {"name": "Run\npytest", "conclusion": "failure"}]}]}


@pytest.fixture
def net(monkeypatch):
    """answers: part of the URL -> JSON, bytes or an HTTPError (`(code, headers, body)`); `asked`: (url, has a key)."""
    class Net:
        answers, asked = {}, []

    def open_(req, most):
        keyed = bool(req.get_header("Authorization"))
        Net.asked.append((req.full_url, keyed))
        got = next(v for k, v in Net.answers.items() if k in req.full_url)
        got = got(keyed) if callable(got) else got
        if isinstance(got, tuple):
            raise urllib.error.HTTPError(req.full_url, got[0], "no", got[1], io.BytesIO(got[2].encode()))
        return got if isinstance(got, bytes) else json.dumps(got).encode()

    Net.answers, Net.asked = {}, []
    monkeypatch.setattr(ci_host, "_open", open_)
    return Net


@pytest.mark.parametrize("status,conclusion,state", [
    ("completed", "success", "passed"), ("completed", "failure", "failed"), ("completed", "timed_out", "failed"),
    ("completed", "cancelled", "ignored"), ("completed", "skipped", "ignored"), ("in_progress", None, "running"),
    ("queued", None, "running")])
def test_the_state_of_a_run(net, status, conclusion, state):
    net.answers["actions/runs"] = {"workflow_runs": [{**RUN, "status": status, "conclusion": conclusion}]}
    run = GitHub("o/r").runs()[0]
    assert (run.state, run.ref, run.workflow) == (state, "dev", ".github/workflows/ci.yml")


def test_a_public_repository_needs_no_key_and_one_request(net):
    net.answers["actions/runs"] = {"workflow_runs": [RUN]}
    GitHub("o/r").runs("abc")
    assert len(net.asked) == 1 and not net.asked[0][1] and "head_sha=abc" in net.asked[0][0]


def test_a_key_without_the_right_does_not_hide_a_public_repository(net):
    net.answers["actions/runs"] = lambda keyed: (403, {}, "Resource not accessible") if keyed else {"workflow_runs": [RUN]}
    assert len(GitHub("o/r", "s3cret").runs()) == 1


def test_no_access_never_names_the_key(net):
    net.answers["actions/runs"] = (404, {}, "Not Found")
    with pytest.raises(HostError) as e:
        GitHub("o/r", "s3cret").runs()
    assert e.value.kind == "access" and "s3cret" not in str(e.value)


def test_the_request_limit_says_when_to_come_back(net):
    net.answers["actions/runs"] = (403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1798452000"}, "")
    with pytest.raises(HostError) as e:
        GitHub("o/r", "k").runs()
    assert e.value.kind == "limit" and e.value.retry_at == dt.datetime.fromtimestamp(1798452000, dt.timezone.utc)
    assert len(net.asked) == 1  # not tried again without the key
    net.answers["actions/runs"] = (429, {"Retry-After": "60"}, "")
    with pytest.raises(HostError) as e:
        GitHub("o/r").runs()
    assert e.value.kind == "limit"


def test_no_network_and_an_unreadable_answer_are_no_access_problem(net, monkeypatch):
    net.answers["actions/runs"] = b"<html>"
    with pytest.raises(HostError) as e:
        GitHub("o/r").runs()
    assert e.value.kind == "other"
    monkeypatch.setattr(ci_host, "_open", lambda *a: (_ for _ in ()).throw(TimeoutError()))
    with pytest.raises(HostError) as e:
        GitHub("o/r").runs()
    assert e.value.kind == "other"


def test_a_failed_run_names_job_step_and_tests(net):
    run = Run(7, "a", "dev", "ci.yml", "failed", RUN["html_url"])
    net.answers = {"/jobs?": JOBS, "annotations": [{"message": "Process completed with exit code 1."}],
                   "/logs": b"2026-12-28T10:00:00.1Z FAILED tests/test_a.py::test_x - assert 1\n"}
    f = GitHub("o/r", "k").failure(run)
    assert (f.job, f.step, f.url) == ("py '3.11'", "Run pytest", "https://github.com/o/r/job/2")
    assert f.tests == ["tests/test_a.py::test_x"]
    net.asked.clear()
    assert GitHub("o/r").failure(run).tests == []  # logs need a key: not even asked
    assert not any("/logs" in url for url, _ in net.asked)


def test_a_redirect_to_another_host_loses_the_key():
    req = ci_host.urllib.request.Request("https://api.github.com/x", headers={"Authorization": "Bearer k"})
    go = lambda url: ci_host._SameHostAuth().redirect_request(req, None, 302, "", {}, url)  # noqa: E731
    assert go("https://blob.example/log").get_header("Authorization") is None
    assert go("https://api.github.com/repositories/1").get_header("Authorization") == "Bearer k"


def test_only_a_github_remote_has_a_host(repo):
    from koi import gitops
    assert ci_host.host_for(repo, "origin", None) is None
    gitops.git("remote", "add", "gh", "git@github.com:o/r.git", cwd=repo)
    assert ci_host.host_for(repo, "gh", None).slug == "o/r"
