"""Film strips and state pictures for koi-shot (`--strip`, `--states`): what a page shows while something happens.

Chromium's screencast sends every frame the page really paints, with the time it was painted, so the times are
measured and not planned, and effects drawn by a script (canvas, timers) are right too. The frames are put in one
picture by the browser itself (`_COMPOSE`), so no image package is needed.
"""
import os
import time

ACTIONS = ("click", "hover", "focus", "scroll", "none")
FRAME_MS = 17        # Chromium paints 60 frames per second: nothing shorter can be seen without slowing
TOLERANCE_MS = 35    # stated on the strip: two frames, for the way from the input to the painted picture
HOLD_MS = 300        # how long a click stays pressed
SETTLE_MS = 300      # before the action: hover effects and page loads end
STATES_MS = 600      # how long each state is watched
MARGIN = 24          # CSS px around the element
MAX_W, MAX_H = 1200, 900  # of the finished picture, so it stays cheap to read
MAX_REAL_MS = 60_000


def parse_strip(text: str) -> tuple[str, str]:
    """`click:#save` -> ("click", "#save"). `scroll` and `none` need no selector: then it is the whole page."""
    action, _, selector = text.partition(":")
    if action not in ACTIONS:
        raise ValueError(f"bad --strip {text!r}: use one of {', '.join(ACTIONS)}, e.g. click:#save")
    if not selector and action not in ("scroll", "none"):
        raise ValueError(f"bad --strip {text!r}: {action} needs a selector, e.g. {action}:#save")
    return action, selector


def check(args) -> None:
    """Refuse options that do not fit together (ValueError)."""
    if args.strip and args.states:
        raise ValueError("--strip and --states make one picture each: run koi-shot twice")
    if args.text and (args.strip or args.states):
        raise ValueError("--text prints text: leave out --strip and --states")
    if args.strip:
        parse_strip(args.strip)
    if not 2 <= args.frames <= 24:
        raise ValueError("bad --frames: use 2..24")
    if args.ms is not None and not 50 <= args.ms <= 10_000:
        raise ValueError("bad --ms: use 50..10000")
    if args.slow is not None and not 1 <= args.slow <= 50:
        raise ValueError("bad --slow: use 1..50")
    if (args.ms or 1000) * (args.slow or 1) > MAX_REAL_MS:
        raise ValueError(f"--ms times --slow is over {MAX_REAL_MS // 1000} seconds")


def pick_slow(asked, ms: int, frames: int, canvas: bool) -> float:
    """How many times slower animations run. Without --slow only when the frames are closer than Chromium paints,
    and never with a canvas, which does not follow."""
    if asked:
        return asked
    step = ms / (frames - 1)
    if step >= FRAME_MS or canvas:
        return 1
    return float(-(-2 * FRAME_MS // step))


def targets(ms: float, frames: int) -> list[float]:
    """Times of the frames after the one "before": the middle of equal parts, so every effect longer than a part is hit."""
    step = ms / (frames - 1)
    return [(i + 0.5) * step for i in range(frames - 1)]


def pick(taken: list[tuple[float, str]], ms: float, frames: int) -> list[dict]:
    """The frames of the strip from all painted ones (`(ms after the action, picture)`, oldest first).

    A frame stays on screen until the next one: at each target it is the last one painted by then. Its time is when it
    was painted, or the target when it still stands there since the cell before."""
    before = [f for f in taken if f[0] < 0] or taken[:1]
    cells, last = [{"at": None, "img": before[-1][1]}], before[-1]
    for at in targets(ms, frames):
        frame = max((f for f in taken if f[0] <= at), key=lambda f: f[0], default=last)
        cells.append({"at": round(at if frame is last else frame[0]), "img": frame[1]})
        last = frame
    return cells


def phase(action: str, at, released) -> str:
    if at is None:
        return "before"
    if action == "click":
        return "pressed" if released is None or at < released else "released"
    return {"hover": "hovered", "focus": "focused", "scroll": "scrolled"}.get(action, "")


class Camera:
    """All frames a page paints, with the wall clock time of each."""

    def __init__(self, page):
        self.page, self.frames = page, []
        self.cdp = page.context.new_cdp_session(page)
        self.cdp.on("Page.screencastFrame", self._frame)

    def _frame(self, event) -> None:
        self.frames.append((event["metadata"]["timestamp"], event["data"]))
        self.cdp.send("Page.screencastFrameAck", {"sessionId": event["sessionId"]})

    def start(self) -> None:
        self.cdp.send("Page.startScreencast", {"format": "png", "everyNthFrame": 1})
        self.page.wait_for_timeout(SETTLE_MS)
        for _ in range(20):
            if self.frames:
                return
            self.page.wait_for_timeout(100)
        raise RuntimeError("Chromium sent no picture of the page")

    def stop(self) -> None:
        self.page.wait_for_timeout(100)  # frames painted in time but still on their way
        self.cdp.send("Page.stopScreencast")

    def slow_down(self, factor: float) -> None:
        self.cdp.send("Animation.enable")
        self.cdp.send("Animation.setPlaybackRate", {"playbackRate": 1 / factor})

    def since(self, start: float, factor: float = 1) -> list[tuple[float, str]]:
        """`(ms after start, picture)`; with slowed animations in the time of the animation."""
        return sorted(((t - start) * 1000 / factor, img) for t, img in self.frames)


def _wait_until(page, moment: float) -> None:
    left = (moment - time.time()) * 1000
    if left > 0:
        page.wait_for_timeout(left)


def _center(box: dict) -> tuple[float, float]:
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def _element(page, selector: str) -> dict:
    """Bring the element on screen and return its box."""
    item = page.locator(selector)
    item.wait_for(state="visible")
    item.evaluate("e => e.scrollIntoView({block:'nearest', inline:'nearest', behavior:'instant'})")
    return item.bounding_box()


def _pointer_away(page, box: dict) -> None:
    """A click before (`--click`) may have left the pointer on the element."""
    size = page.viewport_size
    x, y = _center(box)
    page.mouse.move(1 if x > size["width"] / 2 else size["width"] - 2, 1 if y > size["height"] / 2 else size["height"] - 2)


def _focus(page, selector: str) -> str | None:
    """Focus as the keyboard does it (`:focus-visible`); the note when the element cannot be focused."""
    page.keyboard.press("Shift")
    done = page.locator(selector).evaluate(
        "e => { e.focus({preventScroll:true, focusVisible:true}); return e.getRootNode().activeElement === e }")
    return None if done else f"{selector} cannot be focused"


def _covered_note(page, selector: str) -> str | None:
    """The note when another element lies over the middle of this one and gets the pointer instead."""
    over = page.locator(selector).evaluate("""e => { const b = e.getBoundingClientRect();
        const top = e.getRootNode().elementFromPoint(b.x + b.width/2, b.y + b.height/2);
        return !top || e.contains(top) || top.contains(e) ? "" :
            top.tagName.toLowerCase() + (top.id ? "#" + top.id : "") }""")
    return f"{over} lies over the middle of {selector} and gets the pointer" if over else None


def _moving_pictures(page) -> bool:
    """A canvas or video, which does not follow slowed animations."""
    return page.locator("canvas:visible, video:visible").count() > 0


def _slow_note(slow: float, canvas: bool) -> str:
    return (f"CSS animations ran {slow:g}x slower and the times are theirs. Effects timed by a script "
            f"(setTimeout{', canvas or video, which this page has' if canvas else ''}) were not slowed: "
            f"their real time is {slow:g}x the time shown")


def _crop(page, area: str, box) -> dict:
    """The part of the viewport to show, in CSS px."""
    size = page.viewport_size
    if area == "page" or not (area or box):
        return {"x": 0, "y": 0, "w": size["width"], "h": size["height"]}
    if area:
        box = _element(page, area)
    x, y = max(0, box["x"] - MARGIN), max(0, box["y"] - MARGIN)
    right = min(size["width"], box["x"] + box["width"] + MARGIN)
    bottom = min(size["height"], box["y"] + box["height"] + MARGIN)
    if right - x < 1 or bottom - y < 1:
        raise RuntimeError("the element is outside the visible page")
    return {"x": x, "y": y, "w": right - x, "h": bottom - y}


def _show(page, selector: str, area: str) -> tuple:
    """The box of the element (None without one) and the crop, with the pointer away from the element."""
    box = None
    if selector:
        box = _element(page, selector)
        _pointer_away(page, box)
    crop = _crop(page, area, box)
    if selector and area:
        box = page.locator(selector).bounding_box()  # showing the area may have scrolled
    return box, crop


def film(page, args) -> dict:
    """Do the action of `--strip` once and return the cells and notes of its picture."""
    action, selector = parse_strip(args.strip)
    ms, notes = args.ms or 1000, []
    box, crop = _show(page, selector, args.area)
    canvas = _moving_pictures(page)
    slow = pick_slow(args.slow, ms, args.frames, canvas)
    at = _center(box) if box else (page.viewport_size["width"] / 2, page.viewport_size["height"] / 2)
    if action in ("click", "scroll"):
        page.mouse.move(*at)
    if action in ("click", "hover") and (note := _covered_note(page, selector)):
        notes.append(note)
    camera = Camera(page)
    camera.start()
    if slow != 1:
        camera.slow_down(slow)
    start, released = time.time(), None
    if action == "click":
        page.mouse.down()
        _wait_until(page, start + min(HOLD_MS, ms * 0.4) * slow / 1000)
        released = (time.time() - start) * 1000 / slow
        page.mouse.up()
    elif action == "hover":
        page.mouse.move(*at)
    elif action == "focus" and (note := _focus(page, selector)):
        notes.append(note)
    elif action == "scroll":
        page.mouse.wheel(0, 0.8 * (box or {"height": page.viewport_size["height"]})["height"])
    _wait_until(page, start + ms * slow / 1000)
    camera.stop()

    taken = [f for f in camera.since(start, slow) if f[0] <= ms]
    cells = pick(taken, ms, args.frames)
    for c in cells:
        name = phase(action, c["at"], released)
        c["label"] = name if c["at"] is None else f"{c['at']} ms {name}".strip()
    if action == "none":
        cells[0]["label"] = "start"
    during = [t for t, _ in taken if t >= 0]
    gaps = sorted(b - a for a, b in zip(during, during[1:]))
    if slow != 1:
        notes.append(_slow_note(slow, canvas))
    elif canvas and ms / (args.frames - 1) < FRAME_MS:
        notes.append(f"Not slowed, because a canvas or video does not follow: steps under {FRAME_MS} ms repeat a picture")
    elif len(gaps) >= 3 and gaps[len(gaps) // 2] > ms / (args.frames - 1):
        notes.append(f"This machine painted only every {gaps[len(gaps) // 2]:.0f} ms: --slow 4 shows more of CSS animations")
    zero = {"click": "the press", "none": "the start"}.get(action, f"the {action}")
    held = f", released at {released:.0f} ms" if released is not None else ""
    return {"title": f"{action} {selector}".strip(), "crop": crop, "cells": cells, "notes": notes,
            "about": f"ms after {zero}{held}, measured, within {TOLERANCE_MS} ms"}


def states(page, args) -> dict:
    """One element normal, hovered, focused and pressed; each state is watched, so a change that comes and goes is kept."""
    selector, ms, notes = args.states, args.ms or STATES_MS, []
    box, crop = _show(page, selector, args.area)
    if note := _covered_note(page, selector):
        notes.append(note)
    camera = Camera(page)
    camera.start()
    slow = args.slow or 1
    if slow != 1:
        camera.slow_down(slow)
        notes.append(_slow_note(slow, _moving_pictures(page)))

    def watch(label: str, act) -> dict:
        start = time.time()
        act()
        _wait_until(page, start + ms * slow / 1000)
        page.wait_for_timeout(50)
        seen = camera.since(start, slow)
        during = [{"at": round(t), "img": img} for t, img in seen if t >= 0]
        return {"label": label, "at": None, "img": seen[-1][1], "during": during[:-1]}

    refused = []
    normal = watch("normal", lambda: None)
    focused = watch("focused", lambda: refused.append(_focus(page, selector)))
    if refused[0]:
        focused["label"] = "focused: not possible"
        notes.append(refused[0])
    page.evaluate("document.activeElement && document.activeElement.blur()")
    page.wait_for_timeout(SETTLE_MS)
    hovered = watch("hovered", lambda: page.mouse.move(*_center(box)))
    pressed = watch("pressed", page.mouse.down)
    camera.stop()
    normal["during"] = []
    return {"title": f"states of {selector}", "crop": crop, "cells": [normal, hovered, focused, pressed],
            "notes": notes, "about": f"each after {ms} ms"}


_COMPOSE = """async ({title, about, notes, crop, cells, view, maxW, maxH}) => {
  const load = src => new Promise((ok, no) => { const i = new Image(); i.onload = () => ok(i); i.onerror = no;
    i.src = "data:image/png;base64," + src; });
  const cut = async src => { const i = await load(src), r = i.naturalWidth / view, c = document.createElement("canvas");
    c.width = Math.round(crop.w * r); c.height = Math.round(crop.h * r);
    const g = c.getContext("2d", {willReadFrequently: true});
    g.drawImage(i, crop.x * r, crop.y * r, c.width, c.height, 0, 0, c.width, c.height);
    return {c, d: g.getImageData(0, 0, c.width, c.height).data}; };
  // how many full pixels differ
  const diff = (a, b) => { let s = 0; for (let i = 0; i < a.d.length; i++) s += Math.abs(a.d[i] - b.d[i]); return s / 765; };
  const all = [];
  for (const cell of cells) {
    cell.pic = await cut(cell.img); all.push(cell);
    // A plain transition lies between start and end; a picture off that way is a change that came and went.
    let best = null;
    for (const f of cell.during || []) {
      const pic = await cut(f.img), from = cells[0].pic, whole = diff(from, cell.pic);
      const off = diff(from, pic) + diff(pic, cell.pic) - whole;
      if (off > 8 && off > whole * 0.25 && (!best || off > best.off)) best = {off, pic, at: f.at};
    }
    if (best) all.push({label: cell.label + ", only briefly: " + best.at + " ms", pic: best.pic, brief: true});
  }
  all.forEach((c, i) => { const to = c.during ? all[0] : all[i - 1];
    if (i && !c.brief && diff(c.pic, to.pic) < 0.5) c.label += c.during ? " = normal" : " =";  });
  const gap = 8, label = 32, head = 48 + 16 * notes.length, n = all.length;
  let cols = 1, zoom = 0;
  for (let k = cells[0].during ? n : 1; k <= Math.min(n, 9); k++) {  // states stand in one row
    const rows = Math.ceil(n / k);
    const z = Math.min(2, ((maxW - gap) / k - gap) / crop.w, ((maxH - head - gap) / rows - label - gap) / crop.h);
    if (z >= zoom) { zoom = z; cols = k; } }
  zoom = Math.max(zoom, 0.05);
  const add = (to, tag, css, text) => { const e = document.createElement(tag); e.style.cssText = css;
    if (text) e.textContent = text; to.append(e); return e; };
  const w = Math.max(crop.w * zoom, 116);
  document.body.style.cssText = "margin:0;background:#fff;color:#111;font:12px/16px sans-serif";
  const box = add(document.body, "div", `box-sizing:border-box;padding:${gap}px;width:${Math.max(cols * (w + gap) + gap, 420)}px`);
  box.id = "strip";
  add(box, "div", "font-weight:700;overflow-wrap:anywhere", title);
  add(box, "div", "", about + (cells[0].during ? "" : "; = same picture as before it"));
  for (const t of notes) add(box, "div", "color:#a00", "! " + t);
  const grid = add(box, "div", `display:grid;gap:${gap}px;margin-top:4px;grid-template-columns:repeat(${cols},${w}px)`);
  for (const c of all) { const cell = add(grid, "div", "");
    add(cell, "div", "font-weight:600;overflow-wrap:anywhere", c.label);
    c.pic.c.style.cssText = `display:block;width:${crop.w * zoom}px;height:${crop.h * zoom}px;outline:1px solid #06c`;
    cell.append(c.pic.c); }
  return all.map(c => c.label);
}"""


def compose(browser, picture: dict, view: int, out: str) -> list[str]:
    """Draw the cells side by side into one PNG and return their labels."""
    context = browser.new_context(viewport={"width": MAX_W, "height": MAX_H})
    try:
        page = context.new_page()
        labels = page.evaluate(_COMPOSE, {**picture, "view": view, "maxW": MAX_W, "maxH": MAX_H})
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        page.locator("#strip").screenshot(path=out)
        return labels
    finally:
        context.close()


def shoot(browser, page, args) -> None:
    """`--strip` or `--states`: one PNG at `--out`, and its labels and notes as text."""
    picture = film(page, args) if args.strip else states(page, args)
    labels = compose(browser, picture, page.viewport_size["width"], args.out)
    print(args.out)
    print(f"{picture['title']} ({picture['about']}): " + " | ".join(labels))
    for note in picture["notes"]:
        print(f"! {note}")
