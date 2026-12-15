"""Design system checks (T-255): koi.css is served, motion is pure CSS and guarded, themes exist."""

import re

from koi.web import server

CSS = (server.STATIC / "koi.css").read_text()
INDEX = (server.STATIC / "index.html").read_text()
PAIR = (server.STATIC / "pair.html").read_text()
QR = (server.STATIC / "qr.js").read_text()


def scripts(html):
    return "\n".join(re.findall(r"<script[^>]*>(.*?)</script>", html, re.S))


def test_pages_link_koi_css_and_have_no_inline_style_in_index():
    assert '<link rel="stylesheet" href="/koi.css">' in INDEX
    assert '<link rel="stylesheet" href="/koi.css">' in PAIR
    assert "<style>" not in INDEX


def test_dashboard_js_has_no_scroll_listeners_raf_observers_or_animation_libs():
    js = scripts(INDEX) + "\n" + scripts(PAIR) + "\n" + QR
    for bad in (r"addEventListener\(\s*[\"']scroll", r"\bonscroll\b", r"requestAnimationFrame", r"IntersectionObserver",
                r"\bgsap\b", r"anime\(", r"framer-motion", r"\.animate\(", r"ScrollTrigger", r"lottie"):
        assert not re.search(bad, js, re.I), bad
    assert not re.search(r"<script[^>]+src=\"https?://", INDEX + PAIR)


def test_scroll_animations_are_guarded_and_reduced_motion_is_honoured():
    code = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)
    start = code.index("@supports (animation-timeline:view()){")
    end = code.index("@media (prefers-reduced-motion:reduce)")
    assert "@media (prefers-reduced-motion:no-preference)" in code[:start]
    assert code.count("animation-timeline") == code[start:end].count("animation-timeline") > 0
    assert "@supports (animation-timeline:view())" in CSS
    assert "@media (prefers-reduced-motion:no-preference)" in CSS
    assert re.search(r"@media \(prefers-reduced-motion:reduce\)\{[^}]*animation:none!important", CSS)
    # scroll-linked keyframes only move transform/opacity
    for name in ("koi-reveal", "koi-fill", "koi-progress", "koi-frost", "koi-drift"):
        body = re.search(r"@keyframes " + name + r"\{(.*?)\}\s*(?=@|\Z)", CSS, re.S).group(1)
        props = set(re.findall(r"([a-z-]+):", body)) - {"from", "to"}
        assert props <= {"opacity", "transform"}, (name, props)


def test_light_and_dark_tokens_and_theme_override():
    assert "color-scheme:dark" in CSS and "color-scheme:light" in CSS
    assert ":root[data-theme=light]" in CSS
    assert "prefers-color-scheme:light" in CSS and ":root:not([data-theme=dark])" in CSS
    assert 'localStorage.setItem("koi.theme"' in INDEX and 'id="themeBtn"' in INDEX
    for tok in ("--ok", "--warn", "--bad", "--run", "--koi", "--ease", "--dur-2", "--z-drawer", "--tap"):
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
    for sel in ("#unreleased li b", ".tag.crit"):
        rule = re.search(re.escape(sel) + r"\{([^}]*)\}", CSS).group(1)
        assert "color:var(--koi-ink)" in rule.replace(" ", "").replace("border-color", "")


def test_reveal_never_hides_content():
    body = re.search(r"@keyframes koi-reveal\{(.*?)\}\s*(?=@|\Z)", CSS, re.S).group(1)
    for v in re.findall(r"opacity:\s*([0-9.]+)", body):
        assert float(v) >= 1, body


def _decls(block):
    return dict(re.findall(r"(--[a-z0-9-]+|color-scheme):([^;]+);", block))


def test_light_token_copies_cannot_drift():
    forced = CSS[CSS.index(":root[data-theme=light]{"):CSS.index("@media (prefers-color-scheme:light)")]
    start = CSS.index(":root:not([data-theme=dark]){")
    auto = CSS[start:CSS.index("/* ---------- base components")]
    assert _decls(forced) and _decls(forced) == _decls(auto)
