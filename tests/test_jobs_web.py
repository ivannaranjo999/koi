"""Dashboard Maintenance API (T-166)."""
import json

import pytest

from koi import jobs
from test_supervisor_web import call, home, web  # noqa: F401  (fixtures)


@pytest.fixture(autouse=True)
def reg():
    saved = dict(jobs.REGISTRY)
    jobs.REGISTRY.clear()
    jobs.register(jobs.Job("tidy", "Tidy", "every", lambda e, d: "tidied", every_hours=2))
    yield
    jobs.REGISTRY.clear()
    jobs.REGISTRY.update(saved)


def test_list_and_run(web):
    s, t = call(web + "/api/projects/webby/jobs")
    assert s == 200
    jobs_ = json.loads(t)["jobs"]
    j = jobs_[0]
    assert j["name"] == "tidy" and j["last_run"] is None and j["runnable"] and j["chip"]
    assert {"brain_upkeep", "daily_digest"} <= {x["name"] for x in jobs_}
    assert all({"chip", "reason", "setting", "runnable", "kind"} <= x.keys() for x in jobs_)
    s, t = call(web + "/api/projects/webby/jobs/tidy/run", {})
    assert s == 200 and "tidied" in json.loads(t)["message"]
    assert json.loads(call(web + "/api/projects/webby/jobs")[1])["jobs"][0]["last_run"]


def test_run_refuses_non_runnable(web):
    s, t = call(web + "/api/projects/webby/jobs/daily_digest/run", {})
    assert s == 400 and "not safe" in json.loads(t)["error"]


def test_errors_and_token(web):
    assert call(web + "/api/projects/webby/jobs/nope/run", {})[0] == 400
    assert call(web + "/api/projects/nope/jobs")[0] == 404
    assert call(web + "/api/projects/webby/jobs/tidy/run", {}, token=None)[0] in (401, 403)


def test_unreadable_repo_gives_empty_list(web, monkeypatch):
    monkeypatch.setattr(jobs, "status", lambda *a: 1 / 0)
    assert json.loads(call(web + "/api/projects/webby/jobs")[1]) == {"jobs": []}


def test_failing_chip_and_error(web):
    def boom(e, d):
        raise RuntimeError("disk full")
    jobs.register(jobs.Job("boom", "Boom", "every", boom, every_hours=2))
    call(web + "/api/projects/webby/jobs/boom/run", {})
    j = next(x for x in json.loads(call(web + "/api/projects/webby/jobs")[1])["jobs"] if x["name"] == "boom")
    assert j["last_ok"] is False and j["chip"] == "failing" and "disk full" in j["last_error"]
