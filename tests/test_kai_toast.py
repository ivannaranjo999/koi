"""No "starting kAI" toast when the kAI panel opens (T-651): real dashboard and Chromium, a fake kAI container."""
import shutil
import threading

import pytest

from koi.kai import requests
from koi.supervisor_parts.state_file import requests_dir, submit_request
from koi.web import server
from test_kai_dashboard_setup import finish, kai  # noqa: F401  (fixtures)
from test_supervisor_web import home, supervisor  # noqa: F401  (fixtures)
from test_web_kai import queued, sock, term, wait_for, write_state  # noqa: F401  (fixtures)

OPEN = {"button": lambda page: page.click("#kaiBtn"), "shortcut": lambda page: page.keyboard.press("Control+Shift+K")}


@pytest.fixture(scope="module")
def chromium():
    exe = shutil.which("chromium")
    if not exe:
        pytest.skip("chromium not installed")
    api = pytest.importorskip("playwright.sync_api")
    with api.sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=exe, args=["--no-sandbox"])
        yield browser
        browser.close()


@pytest.fixture
def page(kai, sock, chromium):  # noqa: F811
    write_state()
    srv = server.make_server("127.0.0.1", 0, token="t")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    p = chromium.new_page(viewport={"width": 1280, "height": 800})
    p.goto(f"http://localhost:{srv.server_address[1]}/")
    p.wait_for_function("booted")  # results that were there before the page are never shown
    yield p
    p.close()
    srv.shutdown()
    srv.server_close()


def answer(page, sup, name):
    """The supervisor takes the request and the page reads its result."""
    sup.process_requests()
    page.evaluate("refresh()")
    page.wait_for_function("n => seen.has(n)", arg=name)


def toast(page):
    return page.text_content("#toast")


@pytest.mark.parametrize("how", sorted(OPEN))
def test_opening_a_running_kai_shows_no_toast(page, term, how):  # noqa: F811
    sup, _ = supervisor()
    OPEN[how](page)
    wait_for(queued)  # still asked: a running kAI may have old code or miss a new project
    answer(page, sup, queued()[0].name)
    finish()
    assert page.is_visible("#kaiPanel") and toast(page) == ""


@pytest.mark.parametrize("how", sorted(OPEN))
def test_starting_kai_shows_its_state_in_the_panel_and_no_toast(page, kai, how):  # noqa: F811
    kai.go.clear()  # the image builds
    sup, _ = supervisor()
    for _ in range(2):  # the second time the answer is "kAI is already starting"
        OPEN[how](page)
        wait_for(queued)
        answer(page, sup, queued()[0].name)
        assert toast(page) == ""
        page.wait_for_function("document.querySelector('#kaiPanel').innerText.includes('Starting: ')")
        page.click("#kaiClose")


def test_a_failed_start_request_still_tells(page, monkeypatch):
    def broken():
        raise RuntimeError("no threads left")

    monkeypatch.setattr(requests, "start", broken)
    sup, _ = supervisor()
    page.click("#kaiBtn")
    wait_for(queued)
    answer(page, sup, queued()[0].name)
    assert toast(page) == "no threads left" and page.is_visible("#toast")


def test_another_request_still_shows_its_result(page):
    sup, _ = supervisor()
    path = submit_request("stop_runs")
    assert path.parent == requests_dir()
    answer(page, sup, path.name)
    assert toast(page).startswith("stopped 0 run(s)") and page.is_visible("#toast")
