"""Film strips and states of koi-shot (T-590). The browser tests use small fixed pages and are skipped without Chromium."""
import base64
import importlib.util
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from koi import proof
from koi.runners import docker

FOLDER = Path(docker.image_dir())
SCRIPT = FOLDER / "koi-shot"
spec = importlib.util.spec_from_file_location("koi_strip", FOLDER / "koi_strip.py")
strip = importlib.util.module_from_spec(spec)
spec.loader.exec_module(strip)

BUTTON = "<style>body{margin:60px}button{width:120px;height:40px;border:0;background:#ddd}%s</style>%s"
SHADOW = BUTTON % ("#b:active{animation:s .15s}@keyframes s{0%,100%{box-shadow:0 0 0 10px #f00}}", "<button id=b>Save</button>")
CUT = BUTTON % ("div{overflow:hidden;padding:4px;width:120px}#b:hover{box-shadow:0 0 0 10px #f00}",
                "<div><button id=b>Save</button></div>")
CLOCK = ("<style>body{margin:0}#bar{height:50px;width:0;background:#f00}.go{animation:g 1s linear}"
         "@keyframes g{to{width:1000px}}</style><body onpointerdown=\"bar.className='go'\"><div id=bar></div>")
TIMER = BUTTON % (".on{box-shadow:0 0 0 10px #f00}", "<button id=b onpointerdown=\"this.className='on';"
                  "setTimeout(()=>this.className='',150)\">Save</button>")
CANVAS = BUTTON % ("", "<button id=b>Save</button><canvas width=20 height=20></canvas>")
# red pixels of a picture: how many, and the longest run in one row
RED = """async src => { const i = new Image(); i.src = "data:image/png;base64," + src; await i.decode();
  const c = document.createElement("canvas"); c.width = i.width; c.height = i.height; const g = c.getContext("2d");
  g.drawImage(i, 0, 0); const d = g.getImageData(0, 0, i.width, i.height).data; let n = 0, best = 0;
  for (let y = 0; y < i.height; y++) for (let x = 0, run = 0; x < i.width; x++) { const o = 4 * (y * i.width + x);
    if (d[o] > 200 && d[o+1] < 60 && d[o+2] < 60) { n++; best = Math.max(best, ++run); } else run = 0; }
  return {n, run: best, w: i.width, h: i.height}; }"""


def args(**kw):
    base = dict(strip=None, states=None, text=False, frames=8, ms=None, slow=None, area="")
    return SimpleNamespace(**{**base, **kw})


def test_parse_strip():
    assert strip.parse_strip("click:#a:hover") == ("click", "#a:hover")
    assert strip.parse_strip("none") == ("none", "") and strip.parse_strip("scroll:.list") == ("scroll", ".list")
    for bad in ("click", "hover:", "drag:#a", ""):
        with pytest.raises(ValueError):
            strip.parse_strip(bad)


@pytest.mark.parametrize("bad", [dict(strip="none", states="#a"), dict(strip="none", text=True), dict(strip="none", frames=1),
                                 dict(strip="none", ms=5), dict(strip="none", slow=0.5), dict(strip="none", ms=9000, slow=50)])
def test_check_refuses(bad):
    with pytest.raises(ValueError):
        strip.check(args(**bad))
    strip.check(args(strip="click:#a", slow=4))


def test_slow_only_when_frames_are_too_close():
    assert strip.pick_slow(None, 1000, 8, False) == 1
    assert strip.pick_slow(None, 70, 8, False) == 4
    assert strip.pick_slow(None, 70, 8, True) == 1  # a canvas does not follow
    assert strip.pick_slow(3, 1000, 8, True) == 3


def test_pick_tells_measured_times():
    cells = strip.pick([(-200, "a"), (8, "b"), (152, "c"), (990, "d")], 1000, 5)  # targets 125, 375, 625, 875
    assert [(c["at"], c["img"]) for c in cells] == [(None, "a"), (8, "b"), (152, "c"), (625, "c"), (875, "c")]
    assert [strip.phase("click", t, 300) for t in (None, 8, 301)] == ["before", "pressed", "released"]


def test_every_part_of_the_strip_is_hit():
    assert max(b - a for a, b in zip([0, *strip.targets(1000, 8)], strip.targets(1000, 8))) < 150


def test_image_installs_both_files():
    text = (FOLDER / "Dockerfile").read_text()
    assert "COPY koi-shot koi_strip.py " in text and "/usr/local/lib/koi-shot /tmp/koi-shot/koi_strip.py" in text


@pytest.fixture(scope="module")
def browser():
    sync = pytest.importorskip("playwright.sync_api")
    if not shutil.which("chromium"):
        pytest.skip("chromium not installed")
    with sync.sync_playwright() as pw:
        b = pw.chromium.launch(executable_path=shutil.which("chromium"), args=["--no-sandbox"])
        yield b
        b.close()


@pytest.fixture
def make(browser, tmp_path):
    """Take a picture of a page like koi-shot does: (the picture's data, labels, red pixels)."""
    context = browser.new_context(viewport={"width": 1100, "height": 300})
    page = context.new_page()

    def go(html, **kw):
        page.set_content(html)
        a = args(**kw)
        picture = strip.film(page, a) if a.strip else strip.states(page, a)
        out = tmp_path / "out" / "shots" / "s.png"
        labels = strip.compose(browser, picture, 1100, str(out))
        return picture, labels, page.evaluate(RED, base64.b64encode(out.read_bytes()).decode())
    go.red = lambda img: page.evaluate(RED, img)
    yield go
    context.close()


@pytest.mark.parametrize("html", [SHADOW, TIMER])
def test_short_shadow_on_press_is_on_the_strip_and_in_the_states(make, html, tmp_path):
    picture, labels, red = make(html, strip="click:#b")
    assert len(labels) == 8 and labels[0] == "before" and red["n"] > 1000
    shown = [c["label"] for c in picture["cells"] if make.red(c["img"])["n"]]
    assert shown and all(x.endswith(" ms pressed") for x in shown)
    assert red["w"] <= strip.MAX_W and red["h"] <= strip.MAX_H + 40
    got = proof.collect(tmp_path / "out", tmp_path / "kept", 1, "uiux")  # what "Your OK" and the ticket view show
    assert [f["kind"] for f in got.files] == ["image"]

    _, labels, red = make(html, states="#b")
    assert labels[:2] == ["normal", "hovered = normal"] and labels[2] == "focused" and labels[3] == "pressed = normal"
    assert re.fullmatch(r"pressed, only briefly: \d+ ms", labels[4]) and red["n"] > 1000


def test_effect_cut_off_by_its_container(make):
    picture, _, _ = make(CUT, strip="hover:#b")
    # 10 px on both sides of the 120 px button, but the container leaves 4
    assert make.red(picture["cells"][-1]["img"])["run"] == 128
    assert make.red(picture["cells"][0]["img"])["n"] == 0


@pytest.mark.parametrize("slow", [None, 4])
def test_times_are_within_the_stated_tolerance(make, slow, monkeypatch):
    """The bar grows 1 px per ms from the press on: its width is the true time.

    On a busy machine Chromium itself stops painting for longer than the tolerance, so a take that is off counts only
    when the browser's own frame times show no such stall."""
    cameras, stalls = [], []

    class Camera(strip.Camera):
        def __init__(self, page):
            super().__init__(page)
            cameras.append(self)
    monkeypatch.setattr(strip, "Camera", Camera)
    for _ in range(4):
        picture, _, _ = make(CLOCK, strip="click:body", area="page", frames=12, ms=900, slow=slow)
        cells = picture["cells"][1:]
        assert len({c["at"] for c in cells}) > 6
        off = {c["at"]: abs(make.red(c["img"])["run"] - c["at"]) for c in cells}
        if max(off.values()) <= strip.TOLERANCE_MS:
            return
        times = [t for t, _ in cameras[-1].since(0, slow or 1)][1:]  # the first one is the still page before the press
        stalls.append(max(b - a for a, b in zip(times, times[1:])))
        assert stalls[-1] > strip.TOLERANCE_MS, off
    pytest.skip(f"this machine is too busy to measure: Chromium stopped painting for {min(stalls):.0f} ms or more in every take")


def test_slowing_is_told(make):
    note = make(SHADOW, strip="click:#b", ms=70)[0]["notes"]
    assert "4x slower" in note[0] and "setTimeout" in note[0]
    assert "Not slowed, because a canvas" in make(CANVAS, strip="click:#b", ms=70)[0]["notes"][0]
    assert "canvas or video, which this page has" in make(CANVAS, strip="click:#b", slow=4)[0]["notes"][0]


def test_strip_and_states_tell_the_same_notes(make):
    html = "<div id=d>x</div><div id=top style='position:fixed;top:0;left:0;width:100%;height:100%'></div>"
    states = make(html, states="#d", slow=2)[0]["notes"]
    for kw in (dict(strip="hover:#d", slow=2), dict(strip="focus:#d", slow=2)):
        notes = make(html, **kw)[0]["notes"]
        assert notes and set(notes) <= set(states)
    assert len(states) == 3


def test_scroll_focus_and_running_animation(make):
    _, labels, _ = make("<div style='height:3000px;background:linear-gradient(#fff,#00f)'></div>", strip="scroll")
    assert "scrolled" in labels[-1] and not labels[1].endswith("=")
    picture, labels, _ = make("<div id=d>x</div><button id=b>b</button>", strip="focus:#d")
    assert picture["notes"] == ["#d cannot be focused"]
    _, labels, _ = make(BUTTON % ("#b{animation:s 2s infinite linear}@keyframes s{to{margin-left:200px}}",
                                  "<button id=b>b</button>"), strip="none", frames=4)
    assert labels[0] == "start" and not any(x.endswith("=") for x in labels)


def test_command_through_a_link(browser, tmp_path):
    """The image starts koi-shot through a link in /usr/local/bin; the second file must still be found."""
    link, page, out = tmp_path / "bin-koi-shot", tmp_path / "a.html", tmp_path / "x" / "s.png"
    link.symlink_to(SCRIPT)
    page.write_text(SHADOW)
    r = subprocess.run([sys.executable, str(link), page.as_uri(), "--states", "#b", "--out", str(out)],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert out.exists() and "states of #b" in r.stdout and "only briefly" in r.stdout
    bad = subprocess.run([sys.executable, str(link), page.as_uri(), "--strip", "click"], capture_output=True, text=True)
    assert bad.returncode == 2 and "needs a selector" in bad.stderr


def test_ui_runs_are_asked_for_states_and_a_strip():
    from koi import prompts

    def _up(**kw):
        return prompts.user_prompt("builder", "T-1", "/work", [], True, "b", False, **kw)
    assert prompts.STATES_LINE in _up(design_guide="GUIDE", browser=True)
    for kw in (dict(browser=True), dict(design_guide="GUIDE"), dict(design_guide="GUIDE", browser=False)):
        assert prompts.STATES_LINE not in _up(**kw)
    uiux = (Path(prompts.__file__).parent / "roles" / "uiux.md").read_text()
    for option in ("--states SELECTOR", "--strip click:SELECTOR"):
        assert option in prompts.STATES_LINE and option in uiux
        strip_help = SCRIPT.read_text()
        assert option.split()[0] in strip_help
