"""One time format on the dashboard (T-113): browser locale via Intl, relative times on feeds."""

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
    assert "relEl(e.ts)" in HTML  # events feed
    assert "relEl(c.ts)" in HTML  # history feed
    assert "relEl(r.started)" in HTML  # agents and runs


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
