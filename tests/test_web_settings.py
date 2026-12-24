"""Dashboard Settings API and page (T-072)."""

from koi.web import assets
from koi.web.assets import page_source
import json

import pytest

from koi import paths
from test_supervisor_web import call, home, web  # noqa: F401  (fixtures)

SECRET = "sk-ant-SUPERSECRET-12345"


def post(web, path, body, **kw):
    status, text = call(web + path, body, **kw)
    return status, json.loads(text)


def test_get_global_and_project_schema_grouped(web):
    status, text = call(web + "/api/settings")
    assert status == 200
    d = json.loads(text)
    keys = {s["key"]: s for s in d["settings"]}
    assert keys["max_agents_total"]["type"] == "int" and keys["max_agents_total"]["min"] == 1
    assert keys["max_agents_total"]["help"] and keys["max_agents_total"]["group"] == "limits"
    assert "restart" in keys["max_agents_total"] and d["restart_command"] == "koi down && koi up"
    assert {g["id"] for g in d["groups"]} >= {"billing", "git", "models", "notifications", "runner", "brain"}
    assert keys["git.push"]["scope"] == "global_default"  # project keys are machine-wide defaults here
    p = json.loads(call(web + "/api/projects/webby/settings")[1])
    pk = {s["key"] for s in p["settings"]}
    assert "git.push" in pk and "max_agents_total" not in pk
    assert call(web + "/api/projects/nope/settings")[0] == 404


def test_places_on_items_and_detected_origin_t426(web, tmp_path):
    p = json.loads(call(web + "/api/projects/webby/settings")[1])
    assert [x["id"] for x in p["places"]] == ["commands", "gates", "rules", "data", "knowledge", "tools", "koi"]
    assert [x["title"] for x in p["places"]][-1] == "How koi runs"
    empty = {x["id"]: x["empty"] for x in p["places"]}
    assert "koi rule add NAME TEXT" in empty["rules"] and empty["commands"] is None
    by = {s["key"]: s for s in p["settings"]}
    assert all(s["place"] in empty for s in p["settings"])
    assert by["commands.check"]["place"] == "commands" and by["git.auto_merge"]["place"] == "gates"
    assert by["commands.check"]["origin"] == "built-in default"  # no CI, no verify command: nothing to detect
    flows = tmp_path / "repos" / "webby" / ".github" / "workflows"
    flows.mkdir(parents=True)
    (flows / "ci.yml").write_text("on: push\njobs:\n  t:\n    runs-on: x\n    steps:\n      - run: pytest -q\n")
    check = {s["key"]: s for s in json.loads(call(web + "/api/projects/webby/settings")[1])["settings"]}["commands.check"]
    assert (check["origin"], check["value"], check["set_in_project"]) == ("detected", "koi ci-check", False)
    g = json.loads(call(web + "/api/settings")[1])
    assert all("place" in s for s in g["settings"]) and len(g["places"]) == 7


def test_settings_page_groups_projects_by_place_t426():
    html = page_source()
    render = html[html.index("function renderSettings"):html.index("async function saveSettings")]
    assert "d.project ? placeSections(d) : groupSections(d)" in render
    assert "dataSection(), ...fieldNodes(items" in html  # Data is one flat list, without group headings (T-496)
    assert "koi worked this out from the repo" in html and ".setempty" in assets.css_bundle().decode()


def test_secrets_never_in_get_or_post_responses(web):
    status, body = post(web, "/api/settings", {"changes": {"ANTHROPIC_API_KEY": SECRET}})
    assert status == 200 and body["changed"]
    assert SECRET not in json.dumps(body)
    assert SECRET in paths.secrets_env().read_text()
    text = call(web + "/api/settings")[1]
    assert SECRET not in text
    s = next(x for x in json.loads(text)["settings"] if x["key"] == "ANTHROPIC_API_KEY")
    assert s == {**s, "secret": True, "set": True} and "value" not in s and "default" not in s
    # empty string clears it
    status, body = post(web, "/api/settings", {"changes": {"ANTHROPIC_API_KEY": ""}})
    assert status == 200
    assert SECRET not in paths.secrets_env().read_text()
    s = next(x for x in body["settings"]["settings"] if x["key"] == "ANTHROPIC_API_KEY")
    assert s["set"] is False


def test_bad_secret_error_does_not_echo_value(web):
    status, body = post(web, "/api/settings", {"changes": {"ANTHROPIC_API_KEY": "a\nb" + SECRET}})
    assert status == 400 and SECRET not in json.dumps(body)


def test_post_writes_file_keeps_comments_and_backs_up(web, home):
    f = home / "config" / "koi.yaml"
    f.write_text("# my comment\nmax_agents_total: 2\ndashboard: false\n")
    status, body = post(web, "/api/settings", {"changes": {"max_agents_total": 3}})
    assert status == 200, body
    assert body["restart_needed"] == ["max_agents_total"]
    text = f.read_text()
    assert "# my comment" in text and "max_agents_total: 3" in text
    backups = list(paths.config_backups_dir().glob("*koi.yaml"))
    assert backups, "the writer made a backup"
    # string numbers from form inputs parse too, and reset removes the key
    status, body = post(web, "/api/settings", {"changes": {"max_agents_total": "4"}})
    assert status == 200 and "max_agents_total: 4" in f.read_text()
    status, body = post(web, "/api/settings", {"reset": ["max_agents_total"]})
    assert status == 200 and "max_agents_total" not in f.read_text()
    mp = next(s for s in body["settings"]["settings"] if s["key"] == "max_agents_total")
    assert mp["is_default"] is True


def test_validation_errors_are_per_field_and_write_nothing(web, home):
    f = home / "config" / "koi.yaml"
    before = f.read_text()
    status, body = post(web, "/api/settings", {"changes": {"max_parallel": 0, "dashboard": "maybe", "nope": 1}})
    assert status == 400
    assert set(body["errors"]) == {"max_parallel", "dashboard", "nope"}
    assert f.read_text() == before


def test_project_settings_roundtrip(web, home):
    status, body = post(web, "/api/projects/webby/settings", {"changes": {"git.push": True}})
    assert status == 200, body
    assert "push: true" in paths.project_config("webby").read_text()
    d = json.loads(call(web + "/api/projects/webby/settings")[1])
    push = next(s for s in d["settings"] if s["key"] == "git.push")
    assert push["value"] is True and push["set"] is True
    # a global key is rejected in a project scope
    status, body = post(web, "/api/projects/webby/settings", {"changes": {"max_parallel": 2}})
    assert status == 400 and "max_parallel" in body["errors"]
    assert post(web, "/api/projects/nope/settings", {"changes": {}})[0] == 404


def test_settings_post_needs_token_and_local_host(web, home):
    f = home / "config" / "koi.yaml"
    before = f.read_text()
    body = {"changes": {"max_parallel": 5}}
    assert call(web + "/api/settings", body, token=None)[0] == 403
    assert call(web + "/api/settings", body, token="wrong")[0] == 403
    assert call(web + "/api/settings", body, host="evil.example:7777")[0] == 403
    assert call(web + "/api/settings", host="evil.example:7777")[0] == 403
    assert f.read_text() == before


def test_settings_post_body_must_be_well_formed(web):
    assert post(web, "/api/settings", {"changes": [1]})[0] == 400
    assert post(web, "/api/settings", {"reset": "max_parallel"})[0] == 400


def test_page_has_settings_tab():
    from koi.web import server
    html = page_source()
    assert 'data-tab="settings"' in html and 'id="tab-settings"' in html
    assert 'type:"password"' in html and "Reset to default" in html and "Restart koi to apply" in html


def test_labels_applies_to_and_machine_section(web):
    p = json.loads(call(web + "/api/projects/webby/settings")[1])
    by = {s["key"]: s for s in p["settings"]}
    assert by["billing.per_day_usd"]["applies_to"] == "api"
    assert by["billing.pace"]["applies_to"] == "subscription"
    assert by["git.push"]["applies_to"] == "both"
    assert all(s["label"] for s in p["settings"]) and by["git.push"]["label"] == "Push branches"
    assert p["billing_mode"] in ("subscription", "api")
    mk = {m["key"] for m in p["machine"]}
    assert "dashboard_port" in mk and all(m["readonly"] for m in p["machine"])
    assert not any(k.isupper() for k in mk) and SECRET not in json.dumps(p)
    g = json.loads(call(web + "/api/settings")[1])
    assert "machine" not in g and all("label" in s for s in g["settings"])


def test_origin_and_override_three_levels(web):
    yml = paths.project_config("webby")  # init may write the key; the test starts from "not in the project file"
    yml.write_text("".join(l for l in yml.read_text().splitlines(True) if not l.lstrip().startswith("release_branch:")))
    pv = lambda: {s["key"]: s for s in json.loads(call(web + "/api/projects/webby/settings")[1])["settings"]}
    assert pv()["git.release_branch"]["origin"] == "built-in default"
    # machine-wide default via the global page
    status, body = post(web, "/api/settings", {"changes": {"git.release_branch": "make a"}})
    assert status == 200, body
    g = {s["key"]: s for s in body["settings"]["settings"]}["git.release_branch"]
    assert g["value"] == "make a" and g["overridden_by"] == []
    s = pv()["git.release_branch"]
    assert (s["origin"], s["value"], s["machine_value"], s["set_in_project"]) == ("machine-wide", "make a", "make a", False)
    # project override
    assert post(web, "/api/projects/webby/settings", {"changes": {"git.release_branch": "make b"}})[0] == 200
    s = pv()["git.release_branch"]
    assert (s["origin"], s["value"], s["machine_value"], s["set_in_project"]) == ("project", "make b", "make a", True)
    g = {x["key"]: x for x in json.loads(call(web + "/api/settings")[1])["settings"]}["git.release_branch"]
    assert g["overridden_by"] == ["webby"]
    # reset removes only the project key
    status, body = post(web, "/api/projects/webby/settings", {"reset": ["git.release_branch"]})
    assert status == 200
    s = pv()["git.release_branch"]
    assert (s["origin"], s["value"], s["set_in_project"]) == ("machine-wide", "make a", False)
    assert "release_branch: make a" in paths.global_config().read_text()


def test_settings_view_markup_t260():
    """T-260: plain label first, raw key in a Details line, saved state, confirms, phone card last, 44px targets."""
    from pathlib import Path
    static = Path(__file__).resolve().parents[1] / "src" / "koi" / "web" / "static"
    html = page_source()
    css = assets.css_bundle().decode()
    field = html[html.index("function setField"):html.index("function renderSettings")]
    assert 'el("span",{class:"key"},s.key)' not in field  # the key is no longer inside the label
    assert '"Details: ", el("code",{class:"key"},s.key)' in field
    assert "confirm(`Clear " in field
    render = html[html.index("function renderSettings"):html.index("async function saveSettings")]
    assert 'id:"setState",role:"status"' in render
    assert render.index('kids.push(el("div",{class:"setfoot"}') < render.index("kids.push(phoneCard())")
    assert "if (!confirm(`Sign out " in html[html.index("async function revokeOne"):]
    assert "body[data-place=settings] #projPanel{height:auto" in css
    assert ":is(#tab-settings,#tab-workflow,#tab-mcp,#tab-maintenance) :is(button,select,input" in css
    assert "min-height:var(--tap)" in css
    save = html[html.index("async function saveSettings"):html.index("async function saveSettings")+2500]
    generic = save[save.index("else { toast(e.message, true);"):]
    generic = generic[:generic.index("\n  }\n}")]
    assert "renderSettings()" not in generic  # a failed save keeps the typed values
    assert 'getElementById("setState")' in generic
