"""One time format on the dashboard (T-113): browser locale via Intl, relative times on feeds."""

from koi.web import assets
from koi.web.assets import page_source
import datetime as dt
import json
import os
import re
import shutil
import subprocess

import pytest

from koi.web import server

HTML = page_source()
BLOCK = HTML[HTML.index("// One time format for the whole dashboard"):HTML.index("function relEl(")]


def test_no_ad_hoc_time_formatting_left():
    # every time goes through fmtTime/relTime/relEl; the old helpers and toLocale* calls are gone
    assert "toLocaleString" not in HTML and "toLocaleDateString" not in HTML and "toLocaleTimeString" not in HTML
    assert not re.search(r"\bago\(", HTML) and not re.search(r"\bhm\(", HTML)


def test_feeds_use_relative_time_with_absolute_on_hover():
    assert "function relEl(" in HTML
    rel = HTML[HTML.index("function relEl("):HTML.index("function relEl(") + 200]
    assert "title:fmtTime(ts)" in rel and 'el("time"' in rel and "datetime:ts" in rel
    assert "relEl(d.ts)" in HTML  # decisions of a ticket


def test_times_have_one_set_of_formats_and_one_element_builder_each():
    # house rule one-time-format: a date, a weekday with the time, a relative time, and the three short forms of
    # fmtReset (T-295), all in core.js; no view adds its own
    core = (assets.JS_DIR / "core.js").read_text()
    assert HTML.count("new Intl.DateTimeFormat(") == core.count("new Intl.DateTimeFormat(") == 5 and HTML.count("new Intl.RelativeTimeFormat(") == 1
    assert HTML.count('el("time"') == 2  # relEl and whenEl
    assert "whenEl(t.at)" in HTML  # Done today on Summary


def test_formats_use_the_browser_locale_not_a_fixed_one():
    assert "new Intl.DateTimeFormat(undefined" in HTML
    assert "new Intl.RelativeTimeFormat(undefined" in HTML
    assert "en-US" not in BLOCK and "hour12" not in BLOCK and "\"en\"" not in BLOCK


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize("lang,expect", [
    ("en_US.UTF-8", {"rel": "5 min. ago", "hour": "6:05 PM"}),
    ("es_ES.UTF-8", {"rel": "hace 5 min", "hour": "18:05"}),
])
def test_helpers_follow_the_browser_locale(lang, expect, tmp_path):
    # Runs the real helper block with node's ICU locale set like a browser's (LANG).
    stamp = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=5)).isoformat()
    script = BLOCK + f"""
const abs = fmtTime("2026-12-10T18:05:00Z");
console.log(JSON.stringify({{abs, rel: relTime({json.dumps(stamp)}), now: relTime(new Date().toISOString())}}));
"""
    env = {"PATH": os.environ.get("PATH", ""), "LANG": lang, "LC_ALL": lang, "TZ": "UTC"}
    out = subprocess.run(["node", "-e", script], env=env, capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr[-500:]
    got = json.loads(out.stdout)
    # Node 20+ (ICU 72+) puts U+202F or U+00A0 before AM/PM; compare with plain spaces.
    got["abs"] = got["abs"].replace("\u202f", " ").replace("\u00a0", " ")
    assert expect["rel"] == got["rel"]
    assert expect["hour"] in got["abs"]
    assert got["now"] in ("now", "ahora", "ahora mismo")
    if lang.startswith("es"):
        assert "18:05" in got["abs"] and "PM" not in got["abs"] and "AM" not in got["abs"]


def _node(script, tz, lang="en_GB.UTF-8"):
    env = {"PATH": os.environ.get("PATH", ""), "LANG": lang, "LC_ALL": lang, "TZ": tz}
    out = subprocess.run(["node", "-e", script], env=env, capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr[-500:]
    return json.loads(out.stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize("tz,hour", [("Europe/Madrid", "21:23"), ("America/New_York", "15:23")])
def test_time_tokens_show_in_the_viewers_timezone(tz, hour):
    text = "Paused for usage: resuming at 2026-12-22T20:23+00:00."
    got = _node(BLOCK + f"console.log(JSON.stringify(timeStr({json.dumps(text)})));", tz)
    assert got.startswith("Paused for usage: resuming at ") and got.endswith(f"{hour}.")
    assert "2026-12-22T" not in got


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_time_nodes_and_untouched_text():
    helpers = HTML[HTML.index("// One time format for the whole dashboard"):HTML.index("function money(")]
    soon = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M+00:00")
    plain = "at 2026-12-22T20:23:00+00:00 or 2026-12-22T20:23:00.5+00:00"
    script = "const el = (tag, attrs, ...kids) => ({tag, attrs, kids});\n" + helpers + f"""
console.log(JSON.stringify({{soon: timeNodes("until {soon}."), plain: timeNodes({json.dumps(plain)}),
  str: timeStr({json.dumps(plain)}), none: [timeNodes(null), timeNodes(undefined), timeStr(null)]}}));
"""
    got = _node(script, "UTC")
    before, node, after = got["soon"]
    assert (before, after) == ("until ", ".")
    assert node["tag"] == "time" and node["attrs"]["datetime"] == soon and soon[:4] in node["attrs"]["title"]
    assert re.fullmatch(r"\w{3},? \d\d:\d\d", node["kids"][0])  # near times: weekday and clock, no date
    assert got["plain"] == [plain] and got["str"] == plain
    assert got["none"] == [[], [], ""]
