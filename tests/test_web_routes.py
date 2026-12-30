"""T-483: the server has only the endpoints the page uses; a removed one answers 404 behind the same checks."""
import json
import re

import pytest

from koi import config as config_mod, settings
from koi.web import assets, server
from test_supervisor_web import call, home, web  # noqa: F401  (fixtures)
from test_web_lan import HOST, pair, req, srv  # noqa: F401  (fixture)

P = "/api/projects/webby"
GONE_GET = ["/api/sweeps", "/api/skills", "/api/settings", "/api/decisions", "/api/data?project=webby", "/api/mcp", "/api/mcp/health",
            *(P + x for x in ("/workflow", "/roles", "/roles/programmer", "/roles/programmer/diff", "/skills", "/settings", "/jobs",
                              "/models", "/overhead", "/history", "/commits/abcdef1"))]
GONE_POST = ["/api/settings", "/api/skills/roles", "/api/detect", "/api/mcp", "/api/mcp/assign", "/api/mcp/fs/test",
             "/api/data/webby/mounts",
             *(P + x for x in ("/workflow", "/roles/programmer", "/roles/programmer/reset", "/skills/roles", "/settings", "/release",
                               "/jobs/tidy/run"))]


@pytest.mark.parametrize("path", GONE_GET)
def test_removed_views_answer_404(web, path):  # noqa: F811
    assert call(web + path)[0] == 404


@pytest.mark.parametrize("path", GONE_POST)
def test_removed_actions_answer_404_and_need_the_token_first(web, home, path):  # noqa: F811
    before = (home / "config" / "koi.yaml").read_text()
    assert call(web + path, {"changes": {"max_parallel": 9}})[0] == 404
    assert call(web + path, {}, token="bad")[0] == 403
    assert (home / "config" / "koi.yaml").read_text() == before and not (home / "state" / "requests").exists()


def test_a_repository_is_added_with_the_command(web, home, tmp_path):  # noqa: F811
    status, body = call(web + "/api/projects", {"mode": "add", "repo": str(tmp_path)})
    assert status == 400 and "koi create project --repo" in json.loads(body)["error"]
    assert not (home / "state" / "requests").exists()


def test_put_and_delete_do_nothing(srv):  # noqa: F811
    for method in ("PUT", "DELETE"):
        for path in ("/api/mcp/fs", "/api/stop", "/api/lan"):
            assert req(srv, method, path, None, {"on": True}, token=srv.koi_token, lan=False)[0] == 404
        assert req(srv, method, "/api/stop", "evil.example", {}, token=srv.koi_token, lan=False)[0] == 403
        assert req(srv, method, "/api/stop", HOST, {}, token=srv.koi_token)[0] == 401


def test_every_request_of_the_page_has_a_route_and_every_view_a_reader():
    js = assets.js_bundle().decode()
    asked = {re.sub(r"\$\{[^}]*\}+", "x", p).split("?")[0].replace("/runs/x/", "/runs/1/") for p in re.findall(r'api\([`"](/api/[^`"]+)', js)}
    served = [p for p, _ in server.GETS]
    known = {"/api/queue", "/api/projects/x/closed", "/api/devices/pair-code", "/api/kai/open", "/api/session"}
    assert {p for p in asked if not any(r.fullmatch(p) for r in served)} <= known and len(asked) >= 9
    readers = {"/api/projects/x/tickets/x/proof": "/proof`", "/api/projects/x/tickets/x": "/tickets/${id}`",
               "/api/kai": '"/api/kai"', **{f"/api/projects/x/runs/1/{v}": f"${{base}}/{v}`" for v in ("feed", "transcript", "shots")}}
    for r in served:  # built from a variable in the script, so found by their own words
        by_words = [words for path, words in readers.items() if r.fullmatch(path)]
        assert any(r.fullmatch(p) for p in asked) or (by_words and by_words[0] in js), r.pattern
    for gone in ("/api/settings", "/api/mcp", "/api/skills", "/api/data?", "/workflow", "/roles", "/models", "/jobs", "/overhead",
                 "/history", "/commits", "/release"):
        assert gone not in js, gone


# ---------------------------------------------------------------- POST /api/lan
def lan_setting():
    return settings.get("global", None, "dashboard_lan")["value"]


def test_the_lan_switch_changes_only_dashboard_lan(web, home):  # noqa: F811
    path = home / "config" / "koi.yaml"
    before = config_mod.load_global()
    status, body = call(web + "/api/lan", {"on": True, "max_parallel": 9, "changes": {"max_parallel": 9}})
    assert status == 200 and json.loads(body) == {"ok": True, "restart_needed": True}
    after = config_mod.load_global()
    assert after.dashboard_lan is True and before.dashboard_lan is False
    after.dashboard_lan = False
    assert after == before
    assert json.loads(call(web + "/api/lan", {"on": True})[1])["restart_needed"] is False  # nothing changed
    assert call(web + "/api/lan", {"on": False})[0] == 200 and lan_setting() is False
    text = path.read_text()
    for bad in ({}, {"on": "yes"}, {"on": 1}, {"on": None}):
        assert call(web + "/api/lan", bad)[0] == 400
    assert path.read_text() == text


def test_the_lan_switch_needs_the_token_localhost_and_the_local_port(srv, home):  # noqa: F811
    token = srv.koi_token
    assert req(srv, "POST", "/api/lan", None, {"on": True}, lan=False)[0] == 403  # no token
    assert req(srv, "POST", "/api/lan", "evil.example", {"on": True}, token=token, lan=False)[0] == 403
    assert req(srv, "POST", "/api/lan", HOST, {"on": True}, token=token)[0] == 401  # not paired
    cookie = pair(srv)[1].split(";")[0]
    st, body, _ = req(srv, "POST", "/api/lan", HOST, {"on": True}, cookie=cookie, token=token)
    assert st == 403 and "local port" in body  # a paired phone may read it, not switch it
    assert req(srv, "GET", "/api/lan", HOST, cookie=cookie)[0] == 200
    assert req(srv, "POST", "/api/settings", HOST, {"changes": {"dashboard_lan": True}}, cookie=cookie, token=token)[0] == 404
    assert lan_setting() is False
    assert req(srv, "POST", "/api/lan", None, {"on": True}, token=token, lan=False)[0] == 200 and lan_setting() is True
