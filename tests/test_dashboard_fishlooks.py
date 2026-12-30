"""T-593: the looks of the pond's koi (js/fishlooks.js): from the key, a rare golden one, no twins side by side."""
import json
import shutil
import subprocess

import pytest

from koi.web import assets

node = pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
CODE = (assets.JS_DIR / "fishlooks.js").read_text() + (assets.JS_DIR / "fish.js").read_text()


def run_js(code):
    done = subprocess.run(["node", "-e", CODE + "\n" + code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_the_looks_are_served_before_the_fish():
    assert assets.JS_PARTS.index("fishlooks.js") < assets.JS_PARTS.index("fish.js")


@node
def test_about_a_dozen_looks_with_their_own_names():
    names, count = run_js("console.log(JSON.stringify([[...FISH_LOOKS, FISH_GOLD].map(l=>l.name), FISH_LOOKS.length + 1]))")
    assert 10 <= count <= 14 and len(set(names)) == count


@node
def test_the_same_key_gives_the_same_look():
    code = "console.log(JSON.stringify([...Array(200)].map((_, i)=>fishLookFor('koi/' + i, new Set()).name)))"
    first = run_js(code)
    assert first == run_js(code) and len(set(first)) >= 13


@node
def test_about_one_agent_in_40_is_golden():
    share = run_js("""let gold = 0; const n = 40000;
      for (let i = 0; i < n; i++) if (fishOwnLook(['koi', 'shop', 'site'][i % 3] + '/' + i).gold) gold++;
      console.log(JSON.stringify(gold / n))""")
    assert 0.02 < share < 0.03


@node
def test_five_agents_at_once_never_look_alike():
    twins = run_js("""let twins = 0;
      for (let round = 0; round < 3000; round++){
        const taken = new Set();
        for (let i = 0; i < 5; i++){
          const look = fishLookFor(`p${(round + i) % 4}/${round * 7 + i * 13}`, taken);
          if (!look.gold && taken.has(look)) twins++;
          taken.add(look);
        }
      }
      console.log(JSON.stringify(twins))""")
    assert twins == 0


@node
def test_with_more_agents_than_looks_every_fish_still_has_one():
    used = run_js("""const taken = new Set(), got = [];
      for (let i = 0; i < 30; i++){ const look = fishLookFor('koi/' + i, taken); taken.add(look); got.push(!!look.name); }
      console.log(JSON.stringify([got.every(Boolean), FISH_LOOKS.every(l=>taken.has(l))]))""")
    assert used == [True, True]


@node
def test_sparks_move_and_a_still_picture_has_none():
    drawn = run_js("""let out = [], seen = [];
      const g = new Proxy({}, {get:(t, k)=>(...a)=>{ if (k === 'translate') seen.push(a.join()); }, set:()=>true});
      const f = fishMake('koi/1', [0, 0, 500, 500], 1); f.look = FISH_GOLD;
      fishSparks(g, f, null); out.push(seen.length);
      for (let t = 0; t < 20; t += .1) fishSparks(g, f, t);
      out.push(new Set(seen).size > 5, seen.length < 4 * 200 * .5);
      console.log(JSON.stringify(out))""")
    assert drawn == [0, True, True]
