"""The pairing QR encoder in the dashboard (static/qr.js, T-163). Runs under node; skipped without it."""

import json
import shutil
import subprocess
import textwrap

import pytest

from koi.web import server

QR = server.STATIC / "qr.js"
NODE = shutil.which("node")

CHECK = textwrap.dedent("""
    const QR = require(process.argv[2]);
    const I = QR._internal;
    const out = {};
    out.format_m0 = I.bchFormat(0).toString(2).padStart(15, "0");   // ISO table: level M, mask 0
    out.cases = [];
    for (const text of ["http://192.168.1.224:7777/pair", "x", "a".repeat(100), "a".repeat(200)]) {
      const r = QR.encode(text), n = r.size, m = r.modules;
      let finders = true;
      for (const [cx, cy] of [[3, 3], [n - 4, 3], [3, n - 4]]) for (let dy = -4; dy <= 4; dy++) for (let dx = -4; dx <= 4; dx++) {
        const x = cx + dx, y = cy + dy;
        if (x < 0 || y < 0 || x >= n || y >= n) continue;
        const d = Math.max(Math.abs(dx), Math.abs(dy));
        if (m[y][x] !== (d === 3 || d <= 1)) finders = false;
      }
      let timing = true;
      for (let i = 8; i < n - 8; i++) if (m[6][i] !== (i % 2 === 0) || m[i][6] !== (i % 2 === 0)) timing = false;
      out.cases.push({ version: r.version, size: n, finders, timing, dark: m[n - 8][8], ok: n === r.version * 4 + 17 });
    }
    // Reed-Solomon: data followed by its EC codewords has zero syndromes (textbook data block)
    const d = [32, 91, 11, 120, 209, 114, 220, 77, 67, 64, 236, 17, 236, 17, 236, 17];
    const full = d.concat(I.rsEncode(d, 10));
    const syn = [];
    for (let i = 0; i < 10; i++) {
      let y = 0;
      for (const c of full) y = (y ? I.EXP[(I.LOG[y] + i) % 255] : 0) ^ c;
      syn.push(y);
    }
    out.syndromes = syn;
    let tooLong = false;
    try { QR.encode("a".repeat(300)); } catch (e) { tooLong = e instanceof RangeError; }
    out.too_long_throws = tooLong;
    console.log(JSON.stringify(out));
""")


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_encoder_structure_format_bits_and_reed_solomon(tmp_path):
    script = tmp_path / "check_qr.js"  # the script lives outside the static folder; qr.js path is an argument
    script.write_text(CHECK)
    res = subprocess.run([NODE, str(script), str(QR)], capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr[-500:]
    out = json.loads(res.stdout)
    assert out["format_m0"] == "101010000010010"
    assert all(c["ok"] and c["finders"] and c["timing"] and c["dark"] for c in out["cases"]), out["cases"]
    assert [c["version"] for c in out["cases"]] == [3, 1, 6, 10]
    assert out["syndromes"] == [0] * 10
    assert out["too_long_throws"] is True


def test_qr_is_served_and_pair_page_is_the_static_file():
    # the dashboard loads the encoder from its own origin (CSP default-src 'self')
    assert QR.is_file() and (server.STATIC / "pair.html").is_file()
    assert "PAIR_PAGE" not in server.__dict__
