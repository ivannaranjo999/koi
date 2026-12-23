"""The ticket drawer links a PR only for http(s) addresses (T-315)."""
import json
import re
import shutil
import subprocess

import pytest

from koi.web.assets import page_source

SRC = page_source()


def test_drawer_never_uses_the_pr_value_as_a_raw_href():
    assert 'prLink(t.pr,"pull request")' in SRC
    assert not re.search(r"href:\s*t\.pr\b", SRC)


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize("url,linked", [
    ("https://github.com/o/r/pull/1", True),
    ("http://git.local/o/r/pulls/1", True),
    ("HTTPS://github.com/o/r/pull/1", True),
    ("javascript:alert(1)", False),
    (" JavaScript:alert(1)", False),
    ("javascript:alert(1)//https://x", False),
    ("x\nhttps://github.com", False),
    ("data:text/html,x", False),
    ("//evil.example", False),
    (12, False),
])
def test_pr_link_checks_the_scheme(url, linked):
    start = SRC.index("function prLink(")
    fn = SRC[start:SRC.index("function ticketSummary(", start)]
    script = f"""const el = (tag, attrs, ...kids) => ({{tag, attrs, kids}});
{fn}
console.log(JSON.stringify(prLink({json.dumps(url)}, "pull request")));"""
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr[-500:]
    got = json.loads(out.stdout)
    if linked:
        assert got["tag"] == "a" and got["attrs"]["href"] == url and got["kids"] == ["pull request"]
    else:
        assert got["tag"] == "span" and "href" not in got["attrs"] and got["kids"] == [str(url)]
