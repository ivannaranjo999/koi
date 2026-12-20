"""Subscription costs are labelled API-equivalent (T-115)."""

from koi.web.assets import page_source
import json

from test_supervisor_web import call, home, web, make_repo  # noqa: F401  (fixtures)

from koi.web import server


def test_overview_exposes_billing_mode(web, home, tmp_path):
    from koi import projects

    projects.init_project(make_repo(tmp_path, "apiproj"), "apiproj", billing="api")
    code, body = call(f"{web}/api/overview")
    assert code == 200
    modes = {p["name"]: p["billing_mode"] for p in json.loads(body)["projects"]}
    assert modes["apiproj"] == "api"
    assert modes["webby"] == "subscription"


def test_ui_labels_subscription_costs_only():
    html = page_source()
    assert "API-equivalent (included in your plan)" in html
    assert 'billing_mode==="subscription"' in html
