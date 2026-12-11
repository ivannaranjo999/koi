"""Subscription costs are labelled API-equivalent (T-115)."""

import json

from test_supervisor_web import call, home, web, make_repo  # noqa: F401  (fixtures)

from koi.web import server


def test_overview_exposes_billing_mode(web, home):
    code, body = call(f"{web}/api/overview")
    assert code == 200
    projs = json.loads(body)["projects"]
    assert projs and all(p["billing_mode"] in ("subscription", "api") for p in projs)


def test_ui_labels_subscription_costs_only():
    html = (server.STATIC / "index.html").read_text()
    assert "API-equivalent (included in your plan)" in html
    assert 'billing_mode==="subscription"' in html
