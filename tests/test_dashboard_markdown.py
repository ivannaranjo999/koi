"""The dashboard's markdown reader (T-189): what it formats, and that agent text never becomes markup."""
import json
import shutil
import subprocess

import pytest

from koi.web import assets

SRC = (assets.JS_DIR / "markdown.js").read_text()
CORE = (assets.JS_DIR / "core.js").read_text()
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

# A tiny el() that prints: text is escaped, so a "<" in the output is always a real element.
DOM = r"""
const esc = s => String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;");
const el = (tag, attrs={}, ...kids) => ({html: `<${tag}${Object.entries(attrs).filter(([,v])=>v!==null && v!==undefined && v!==false)
  .map(([k,v])=>` ${k}="${esc(v)}"`).join("")}>` + kids.flat().filter(k=>k!==null && k!==undefined && k!==false).map(show).join("") + `</${tag}>`});
const show = n => n.html===undefined ? esc(n) : n.html;
"""


def _run(expr):
    front = CORE[CORE.index("function splitFront("):CORE.index("function openSheet(")]
    times = CORE[CORE.index("// One time format for the whole dashboard"):CORE.index("function money(")]
    script = DOM + front + times + SRC + f"\nconsole.log(JSON.stringify({expr}));"
    out = subprocess.run(["node", "-"], input=script, capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr[-800:]
    return json.loads(out.stdout)


def view(text):
    html = _run(f"show(mdView({json.dumps(text)}))")
    assert html.startswith('<div class="md">') and html.endswith("</div>")
    return html[len('<div class="md">'):-len("</div>")]


def inline(text):
    return _run(f"mdInline({json.dumps(text)}).map(show).join('')")


@needs_node
@pytest.mark.parametrize("text,html", [
    ("## Goal\none\ntwo\n\nthree", '<h4 class="mdh2">Goal</h4><p>one\ntwo</p><p>three</p>'),
    ("- a\n- b\n  - c\n\ntext", "<ul><li><p>a</p></li><li><p>b</p><ul><li><p>c</p></li></ul></li></ul><p>text</p>"),
    ("1. a\n  - b\n2. c", "<ol><li><p>a</p><ul><li><p>b</p></li></ul></li><li><p>c</p></li></ol>"),
    ("3. a\n\n4. b", '<ol start="3"><li><p>a</p></li><li><p>b</p></li></ol>'),
    ("- a\n  wrapped\nlazy", "<ul><li><p>a\nwrapped\nlazy</p></li></ul>"),
    ("> q\n> - x", "<blockquote><p>q</p><ul><li><p>x</p></li></ul></blockquote>"),
    ("a\n\n---\nb", "<p>a</p><hr></hr><p>b</p>"),
    ("was built in\n2026. Then", "<p>was built in\n2026. Then</p>"),
    ("", ""),
])
def test_blocks(text, html):
    assert view(text) == html


@needs_node
def test_code_blocks_keep_their_text():
    assert view("```py\n# not a title\n  **x**\n```\nend") == \
        '<pre tabindex="0" aria-label="Code: py"><code># not a title\n  **x**</code></pre><p>end</p>'
    assert "<code>a\n\nb</code>" in view("- x\n  ```\n  a\n\n  b\n  ```")
    assert "<code>- a\n- b</code>" in view("- ```\n  - a\n  - b\n  ```")
    assert view("```\nnever closed").endswith("<code>never closed</code></pre>")
    assert "<code>four\n  six</code>" in view("p\n\n    four\n      six")


@needs_node
def test_tasks_tables_and_front_matter():
    tasks = view("- [ ] open\n- [x] shut")
    assert 'aria-label="open"' in tasks and 'aria-label="done"' in tasks and "[x]" not in tasks
    table = view("| a | b |\n|---|--:|\n| `x` | 1 \\| 2 |\n| only |\n\nafter")
    assert "<th>a</th>" in table and '<td style="text-align:right">1 | 2</td>' in table
    assert table.count("<td") == 4 and table.endswith("<p>after</p>")
    assert "<table>" not in view("a | b\nc | d")
    assert view("---\nid: T-1\n---\n# Hi") == \
        '<pre tabindex="0" aria-label="Code: header"><code>---\nid: T-1\n---</code></pre><h3 class="mdh1">Hi</h3>'


@needs_node
@pytest.mark.parametrize("text,html", [
    ("**b** *i* _i_ ~~s~~ `c*d*`", "<strong>b</strong> <em>i</em> <em>i</em> <del>s</del> <code>c*d*</code>"),
    ("***x***", "<strong><em>x</em></strong>"),
    ("``a`b``", "<code>a`b</code>"),
    ("a  \nb", "a<br></br>b"),
    (r"\*no\*", "*no*"),
    # names and globs of code stay as written
    ("src/*.py and tests/*.py", "src/*.py and tests/*.py"),
    ("**/*.lock, **/x.lock", "**/*.lock, **/x.lock"),
    ("koi/__init__.py my_long_name 2*3*4", "koi/__init__.py my_long_name 2*3*4"),
])
def test_inline(text, html):
    assert inline(text) == html


@needs_node
def test_links_only_http_and_no_images_are_loaded():
    a = '<a href="https://x.io/a_(b)" target="_blank" rel="noopener noreferrer">'
    assert inline("[t](https://x.io/a_(b))") == a + "t</a>"
    assert inline("(see https://x.io/a_(b)).") == "(see " + a + "https://x.io/a_(b)</a>)."
    assert inline("[t](docs/a.md)") == "t (docs/a.md)"
    for bad in ("[t](javascript:alert(1))", "[t](data:text/html,x)", "[t](//evil.example)", "<javascript:alert(1)>"):
        assert "<a" not in inline(bad), bad
    img = view("![alt](https://x.io/p.png)")
    assert "<img" not in img and ">alt</a>" in img


@needs_node
def test_html_in_the_text_stays_text():
    out = view("<img src=x onerror=alert(1)>\n\n# <script>x</script>\n\n| <b> | c |\n|--|--|\n| <i> | d |\n\n`<u>`\n\n```\"><svg>\n<p>\n```")
    for tag in ("<img", "<script", "<b>", "<i>", "<u>", "<svg"):
        assert tag not in out
    code = "\n".join(line.split("//")[0] for line in SRC.splitlines())
    for unsafe in ("innerHTML", "insertAdjacentHTML", "outerHTML", "DOMParser"):
        assert unsafe not in code


@needs_node
def test_times_follow_the_viewers_zone():
    assert '<time datetime="2026-12-22T20:23+00:00"' in view("- until **2026-12-22T20:23+00:00**")


@needs_node
def test_odd_input_is_fast_and_never_fails():
    slow = _run("""(()=>{ const t0 = Date.now();
      for (const s of ["**a ", "*a ", "`", "[", "[a](", "> ", "- ", "  - ", "| - ", " ", "~~~\\n", "(((", "_a"])
        for (const text of [s.repeat(5000), (s+"\\n").repeat(3000), Array.from({length:60},(_,i)=>"  ".repeat(i)+s).join("\\n")]) show(mdView(text));
      show(mdView(null)); return Date.now()-t0; })()""")
    assert slow < 15000


@needs_node
def test_a_shortened_text_keeps_no_half_mark():
    ticket = (assets.JS_DIR / "ticket.js").read_text()
    clip = ticket[ticket.index("function clip("):ticket.index("// The first paragraph under")]
    cut = lambda text, n: _run(f"(()=>{{ {clip}; return clip({json.dumps(text)}, {n}); }})()")
    assert cut("one `two` **three four five**", 24) == "one `two` three four…"
    assert cut("run `koi show T-1 --full` now", 16) == "run koi show…"
    assert cut("`a` **b**", 40) == "`a` **b**"


def test_the_ticket_view_and_questions_use_the_reader():
    js = {n: (assets.JS_DIR / n).read_text() for n in ("ticket.js", "questions.js", "holds.js")}
    assert "mdView(body)" in js["ticket.js"] and "mdView(h.text)" in js["ticket.js"] and "mdView(shown)" in js["ticket.js"]
    assert "mdInline(shortAbout(body)" in js["ticket.js"] and "mdInline(q.text)" in js["questions.js"] and "mdInline(q)" in js["holds.js"] and "mdInline(q)" in js["ticket.js"]
    assert "mdInline(i.text)" in (assets.JS_DIR / "runfeed.js").read_text()
    assert assets.JS_PARTS.index("core.js") < assets.JS_PARTS.index("markdown.js") < assets.JS_PARTS.index("ticket.js")
    assert "markdown.css" in assets.CSS_PARTS
