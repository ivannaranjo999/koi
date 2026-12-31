"""Design system checks (T-255): koi.css is served, motion is pure CSS and guarded, themes exist."""

import colorsys
import json
import re
import shutil
import subprocess

import pytest

from koi.web import assets, server
from webpage import page_source

CSS = assets.css_bundle().decode()
INDEX = page_source()
PAIR = (server.STATIC / "pair.html").read_text()
QR = (server.STATIC / "qr.js").read_text()


def scripts(html):
    return "\n".join(re.findall(r"<script[^>]*>(.*?)</script>", html, re.S))


def test_pages_link_koi_css_and_have_no_inline_style_in_index():
    assert '<link rel="stylesheet" href="/koi.css">' in INDEX
    assert '<link rel="stylesheet" href="/koi.css">' in PAIR
    assert "<style>" not in INDEX


def test_dashboard_js_has_no_scroll_listeners_raf_observers_or_animation_libs():
    js = scripts(INDEX) + "\n" + assets.js_bundle().decode() + "\n" + scripts(PAIR) + "\n" + QR
    # one exception, not an animation: the Done column loads its next page when its end comes into view (T-180)
    js = js.replace((assets.JS_DIR / "donecol.js").read_text(), "", 1)
    js = js.replace((assets.JS_DIR / "pondloop.js").read_text(), "", 1)  # T-563: the one animation, stopped when unseen
    # T-594, wanted by the ticket: on Summary each agent's own fish of the pond swims beside its text. Its one loop
    # stops when unseen, without agents and with reduced motion (test_dashboard_fishcam.py).
    js = js.replace((assets.JS_DIR / "fishcam.js").read_text(), "", 1)
    for bad in (r"addEventListener\(\s*[\"']scroll", r"\bonscroll\b", r"requestAnimationFrame", r"IntersectionObserver",
                r"\bgsap\b", r"anime\(", r"framer-motion", r"\.animate\(", r"ScrollTrigger", r"lottie"):
        assert not re.search(bad, js, re.I), bad
    assert not re.search(r"<script[^>]+src=\"https?://", INDEX + PAIR)


def test_nothing_animates_outside_the_pond():  # T-566
    for path in sorted(assets.CSS_DIR.glob("*.css")):
        if path.name == "pond.css":
            continue
        css = re.sub(r"/\*.*?\*/", "", path.read_text(), flags=re.S)
        css = re.sub(r"(animation|transition|scroll-behavior):(none|auto)!important", "", css)
        assert not re.search(r"@keyframes|(?<![\w-])(animation|transition)[a-z-]*:|timeline", css), path.name
    pair = re.sub(r"prefers-reduced-motion", "", PAIR)
    assert not re.search(r"@keyframes|(animation|transition)[a-z-]*:", pair)
    assert "cursorBlink:false" in INDEX and "reveal" not in scripts(INDEX)
    assert re.search(r"@media \(prefers-reduced-motion:reduce\)\{[^}]*animation:none!important", CSS)


def test_light_and_dark_tokens_and_theme_override():
    assert "color-scheme:dark" in CSS and "color-scheme:light" in CSS
    assert ":root[data-theme=light]" in CSS
    assert "prefers-color-scheme:light" in CSS and ":root:not([data-theme=dark])" in CSS
    assert 'localStorage.setItem("koi.theme"' in INDEX and 'id="themeBtn"' in INDEX
    for tok in ("--ok", "--warn", "--bad", "--run", "--koi", "--z-toast", "--tap"):
        assert tok + ":" in CSS


def _lum(h):
    c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [x / 12.92 if x <= .03928 else ((x + .055) / 1.055) ** 2.4 for x in c]
    return .2126 * c[0] + .7152 * c[1] + .0722 * c[2]


def _ratio(a, b):
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + .05) / (lb + .05)


def _tokens(block):
    return dict(re.findall(r"(--[a-z0-9-]+):(#[0-9a-f]{6})", block))


def test_text_and_status_colours_meet_aa_on_their_surfaces():
    dark = _tokens(CSS[CSS.index(":root{"):CSS.index(":root[data-theme=light]")])
    light = _tokens(CSS[CSS.index(":root[data-theme=light]"):CSS.index("@media (prefers-color-scheme:light)")])
    for t in (dark, light):
        for surface in ("--bg", "--card", "--card2", "--inset"):
            for fg in ("--text", "--muted", "--ok", "--warn", "--bad", "--info", "--idle", "--run", "--koi-ink", "--koi2"):
                assert _ratio(t[fg], t[surface]) >= 4.5, (fg, surface, _ratio(t[fg], t[surface]))
        assert _ratio(t["--on-koi"], t["--koi"]) >= 4.5


def test_koi_accent_is_not_used_as_text_colour():
    import re
    for sel in (".tag.crit",):
        rule = re.search(re.escape(sel) + r"\{([^}]*)\}", CSS).group(1)
        assert "color:var(--koi-ink)" in rule.replace(" ", "").replace("border-color", "")


def _decls(block):
    return dict(re.findall(r"(--[a-z0-9-]+|color-scheme):([^;]+);", block))


def test_light_token_copies_cannot_drift():
    forced = CSS[CSS.index(":root[data-theme=light]{"):CSS.index("@media (prefers-color-scheme:light)")]
    start = CSS.index(":root:not([data-theme=dark]){")
    auto = CSS[start:CSS.index("/* ---------- base components")]
    assert _decls(forced) and _decls(forced) == _decls(auto)


# T-562: the water palette, day and night. Mirrors the brain note "Map - Design System".
PALETTE = {
    "dark": {"--bg": "#12292f", "--card": "#152c32", "--card2": "#1d383f", "--text": "#e8f1ee", "--muted": "#a3bab6",
             "--line": "#2f4c53", "--koi": "#ff8263", "--ok": "#86cfae"},
    "light": {"--bg": "#cbdcd6", "--card": "#f1f6f4", "--text": "#11271f", "--muted": "#456058", "--line": "#c3d3cd",
              "--koi": "#c8331a", "--ok": "#25694f"},
}
# the palettes before this one (pre-T-255, T-255, T-276)
OLD = {"--bg": {"#071b21", "#0d2330", "#f6f2ea", "#24344d", "#faf6ee"}, "--card": {"#16394a", "#2d3f5c", "#fffdf8"},
       "--koi": {"#ff8a5b", "#ff9b73", "#e0673a", "#f2a093", "#e8907f"}}


def _themes():
    return {"dark": _tokens(CSS[CSS.index(":root{"):CSS.index(":root[data-theme=light]")]),
            "light": _tokens(CSS[CSS.index(":root[data-theme=light]"):CSS.index("@media (prefers-color-scheme:light)")])}


def test_palette_is_the_documented_water_palette_not_the_old_one():
    for name, t in _themes().items():
        for tok, val in PALETTE[name].items():
            assert t[tok] == val, (name, tok, t[tok])
        for tok, old in OLD.items():
            assert t[tok] not in old, (name, tok, t[tok])


def test_every_text_surface_pair_meets_aa_in_both_themes():
    fgs = ("--text", "--muted", "--ok", "--warn", "--bad", "--info", "--idle", "--run", "--koi-ink", "--koi2", "--navy", "--done-text")
    for name, t in _themes().items():
        for surface in ("--bg", "--bg2", "--card", "--card2", "--inset", "--inset2"):
            for fg in fgs:
                assert _ratio(t[fg], t[surface]) >= 4.5, (name, fg, surface, _ratio(t[fg], t[surface]))
        assert _ratio(t["--on-koi"], t["--koi"]) >= 4.5, name
        # header and nav re-scope text tokens onto the --hdr-bg layer (the frosted sheet in both themes)
        hdr = "#" + "".join(f"{int(x):02x}" for x in re.search(
            r"--hdr-bg:rgba\((\d+),(\d+),(\d+)", CSS[CSS.index(":root{" if name == "dark" else ":root[data-theme=light]"):]).groups())
        for fg in ("--nav-text", "--nav-muted", "--nav-ink", "--nav-ok", "--nav-warn", "--nav-bad"):
            for surface in (hdr, t["--nav-btn"]):
                assert _ratio(t[fg], surface) >= 4.5, (name, fg, surface)


def _mix(a, b, share):
    """color-mix(in srgb, a share%, b)"""
    return "#" + "".join(f"{round(int(a[i:i + 2], 16) * share + int(b[i:i + 2], 16) * (1 - share)):02x}" for i in (1, 3, 5))


def _hsl(h, s, light):
    return "#" + "".join(f"{round(c * 255):02x}" for c in colorsys.hls_to_rgb(h / 360, light, s))


def test_every_tag_and_chip_colour_on_the_card_meets_aa_in_both_themes():  # T-565
    board = (assets.CSS_DIR / "board.css").read_text() + (assets.CSS_DIR / "groups.css").read_text()
    shares = {int(n) / 100 for n in re.findall(r"color-mix\(in srgb,var\(--(?:tint|st)\) (\d+)%,var\(--card2\)\)", board)}
    assert shares, "the tint rules of tags and chips"
    tints = set(re.findall(r"--(?:tint|st):var\((--[a-z-]+)\)", board)) - {"--gc"}
    assert {"--muted", "--ok", "--warn", "--bad", "--info", "--idle", "--run", "--koi-ink", "--text"} <= tints
    for name, t in _themes().items():
        card = t["--card2"]
        sat, light = (int(v) / 100 for v in re.search(r"--group-sl:(\d+)% (\d+)%", CSS[CSS.index(
            ":root{" if name == "dark" else ":root[data-theme=light]{"):]).groups())
        for share in shares:
            for tok in tints:
                ground = _mix(t[tok], card, share)
                for fg in ("--text", tok):  # neutral tags write in --text, coloured ones in their own colour
                    assert _ratio(t[fg], ground) >= 4.5, (name, fg, tok, _ratio(t[fg], ground))
            for hue in range(360):  # "part of" tags: the group's colour under --text, whatever its hue
                ground = _mix(_hsl(hue, sat, light), card, share)
                assert _ratio(t["--text"], ground) >= 4.5, (name, "group", hue)
        assert _ratio(card, t["--ok"]) >= 4.5, (name, "running agent: card colour on --ok")


def test_nothing_on_the_board_place_moves():  # T-565
    board = (assets.CSS_DIR / "board.css").read_text()
    assert "#projPanel *,#projPanel *::before,#projPanel *::after{animation:none!important;transition:none!important}" in board
    for name in ("board.css", "groups.css"):
        css = re.sub(r"animation:none!important|transition:none!important", "", (assets.CSS_DIR / name).read_text())
        assert not re.search(r"(animation|transition):", css), name


def test_components_use_tokens_not_raw_colours():
    rules = re.sub(r"/\*.*?\*/", "", CSS[CSS.index("/* ---------- base components"):], flags=re.S)
    rules = rules.replace("div.qr{background:#fff;", "div.qr{")  # a QR code needs pure white to scan
    assert not re.findall(r"#[0-9a-fA-F]{3,8}\b|rgba?\(", rules)
    assert not re.search(r"(fill|stroke)=\"#(?!000\")", INDEX + PAIR)  # QR modules stay black


def test_white_qr_rule_only_matches_the_qr_div():
    # T-427: the queue reason <p class="qr"> must not get the QR code's white box
    rules = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)
    selectors = [m.group(1).strip() for m in re.finditer(r"([^{}]+)\{[^{}]*background:#fff", rules)]
    assert selectors == ["div.qr"], selectors
    assert not re.search(r"(?<![\w-])\.qr\b(?!\s*svg)", re.sub(r"div\.qr", "", rules))


def test_done_tickets_use_a_token_colour_not_opacity():
    rule = re.search(r"\.tk\.done\{([^}]*)\}", CSS).group(1)
    assert "opacity" not in rule and "var(--done-text)" in rule


def test_favicon_uses_only_the_koi_palette():
    svg = (server.STATIC / "favicon.svg").read_text()
    hexes = {h.lower() for h in re.findall(r"#[0-9a-fA-F]{6}\b", svg)}
    allowed = {v for theme in PALETTE.values() for v in theme.values()}
    old = {v for vals in OLD.values() for v in vals} | {"#0b2a33"}
    assert hexes and hexes <= allowed and not hexes & old, hexes


def test_header_inputs_sit_on_the_nav_layer():
    # light header text is cream; an input on --inset (paper) would hide it (T-276)
    assert "--inset:var(--nav-btn)" in re.search(r"\nheader\{(--text[^}]*)\}", CSS).group(1)


def test_light_header_and_nav_are_light_not_navy():
    """T-314: in light mode the top bar and side menu use the paper surfaces; --nav-* equal the normal light tokens."""
    forced = CSS[CSS.index(":root[data-theme=light]"):CSS.index("@media (prefers-color-scheme:light)")]
    auto = CSS[CSS.index(":root:not([data-theme=dark]){"):CSS.index("/* ---------- base components")]
    for block in (forced, auto):
        t = _tokens(block)
        r, g, b = (int(x) for x in re.search(r"--hdr-bg:rgba\((\d+),(\d+),(\d+)", block).groups())
        assert _lum(f"#{r:02x}{g:02x}{b:02x}") > 0.7
        for nav, normal in (("--nav-text", "--text"), ("--nav-muted", "--muted"), ("--nav-ink", "--koi-ink"),
                            ("--nav-line", "--line"), ("--nav-btn", "--card2"), ("--nav-ok", "--ok"),
                            ("--nav-warn", "--warn"), ("--nav-bad", "--bad")):
            assert t[nav] == t[normal], (nav, t[nav], t[normal])
    assert t["--nav-btn"] == t["--card2"]
    for nav, normal in (("--nav-panel", "--panel"), ("--nav-panel2", "--panel2")):
        for block in (forced, auto):
            assert re.search(nav + r":(rgba\([^)]*\))", block).group(1) == re.search(normal + r":(rgba\([^)]*\))", block).group(1)
    assert "--hdr-bg:rgba(21,44,50,.86)" in CSS[CSS.index(":root{"):CSS.index(":root[data-theme=light]")]


def test_fonts_come_from_koi_itself_and_headings_use_the_serif():
    assert assets.CSS_PARTS[0] == "fonts.css"
    faces = re.findall(r"@font-face\{([^}]*)\}", CSS)
    assert len(faces) == 2
    for face in faces:
        assert "font-display:swap" in face
        name = re.search(r"src:url\(/vendor/([^)]+)\)", face).group(1)
        assert name in assets.PAGE_FONTS and assets.vendor_file(name)[0][:4] == b"wOF2"
    assert re.search(r'--font:"Schibsted Grotesk",-apple-system,', CSS) and "--serif:Newsreader,Georgia," in CSS
    assert "h1,h2,h3,h4,h5,h6{font-family:var(--serif)" in CSS
    assert "text-transform:uppercase" not in "".join(re.findall(r"h[1-6][^{}]*\{[^}]*\}", CSS))


def test_overlay_colours_meet_aa():  # T-566: ticket view, run feed, time bars, dialogs and the kAI terminal
    for name, t in _themes().items():
        for surface in ("--bg2", "--code", "--term-bg"):
            for fg in ("--text", "--muted", "--ok", "--warn", "--bad", "--info", "--idle", "--run", "--koi-ink"):
                assert _ratio(t[fg], t[surface]) >= 4.5, (name, fg, surface)
        assert _ratio(t["--term-white"], t["--term-bg"]) >= 4.5, name
        for mark in ("--run", "--muted", "--koi", "--ok"):  # bars and stage lines: 3:1 for graphics
            assert _ratio(t[mark], t["--bg2"]) >= 3, (name, mark)


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_stage_steps_of_the_ticket_view():
    core = (assets.JS_DIR / "core.js").read_text()
    ticket = (assets.JS_DIR / "ticket.js").read_text()
    script = core[core.index("const STAGES_OFF"):core.index("function sec(")]
    script += ticket[ticket.index("function stageTrail"):ticket.index("// The answer field")]
    script += """
const el = (tag, a, ...kids) => ({tag, a: a||{}, kids: kids.filter(k => k != null)});
const cols = ["backlog","planned","review","needs_human","done"].map(id => ({id, title: id}));
const show = st => { const o = stageTrail(cols, st); return o && o.kids.map(li => [li.kids[0], li.a.class]); };
console.log(JSON.stringify([show("review"), show("done"), show("paused"), stageTrail(undefined, "done")]));"""
    r = subprocess.run(["node", "-"], input=script, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    review, done, paused, unknown = json.loads(r.stdout)
    assert review == [["planned", "d"], ["review", "n"], ["Done", None]]
    assert done == [["planned", "d"], ["review", "d"], ["Done", "d n"]]
    assert paused is None and unknown is None
