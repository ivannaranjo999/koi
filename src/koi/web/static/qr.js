/* Small QR Code encoder for the dashboard's pairing card. Client-side only, no network.
 * KoiQR.encode(text) -> {version, size, modules}: modules[y][x] is true for a dark module.
 * Byte mode, error correction level M, versions 1-10 (about 200 bytes). Throws when the text is longer.
 * Written from the ISO/IEC 18004 model 2 rules; tested in tests/test_web_qr.py (needs node, else skipped). */
(function (root) {
  "use strict";

  // Index = version. Level M: EC codewords per block, number of blocks, data codewords in total.
  const EC_PER_BLOCK = [0, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26];
  const BLOCKS = [0, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5];
  const DATA_CW = [0, 16, 28, 44, 64, 86, 108, 124, 154, 182, 216];
  const ALIGN = [[], [], [6, 18], [6, 22], [6, 26], [6, 30], [6, 34], [6, 22, 38], [6, 24, 42], [6, 26, 46], [6, 28, 50]];

  // GF(256) with the QR polynomial 0x11D.
  const EXP = new Array(512);
  const LOG = new Array(256);
  (function initGf() {
    let x = 1;
    for (let i = 0; i < 255; i++) {
      EXP[i] = x;
      LOG[x] = i;
      x <<= 1;
      if (x & 0x100) x ^= 0x11d;
    }
    for (let i = 255; i < 512; i++) EXP[i] = EXP[i - 255];
  })();

  function gmul(a, b) { return a && b ? EXP[LOG[a] + LOG[b]] : 0; }

  // Generator polynomial prod(x - a^i), i < deg, leading 1 dropped (highest power first).
  function rsGenerator(deg) {
    let g = [1];
    for (let i = 0; i < deg; i++) {
      const n = new Array(g.length + 1).fill(0);
      for (let j = 0; j < g.length; j++) {
        n[j] ^= g[j];
        n[j + 1] ^= gmul(g[j], EXP[i]);
      }
      g = n;
    }
    return g.slice(1);
  }

  function rsEncode(data, deg) {
    const gen = rsGenerator(deg);
    const rem = new Array(deg).fill(0);
    for (const byte of data) {
      const factor = byte ^ rem[0];
      rem.shift();
      rem.push(0);
      for (let i = 0; i < deg; i++) rem[i] ^= gmul(gen[i], factor);
    }
    return rem;
  }

  // Byte-mode bit stream for one version, padded to the data capacity.
  function dataCodewords(bytes, version) {
    const bits = [];
    const push = (value, n) => { for (let i = n - 1; i >= 0; i--) bits.push((value >>> i) & 1); };
    const countBits = version < 10 ? 8 : 16;
    push(0b0100, 4);
    push(bytes.length, countBits);
    for (const b of bytes) push(b, 8);
    const cap = DATA_CW[version] * 8;
    push(0, Math.min(4, cap - bits.length));
    push(0, (8 - (bits.length % 8)) % 8);
    for (let pad = 0xec; bits.length < cap; pad = pad === 0xec ? 0x11 : 0xec) push(pad, 8);
    const out = [];
    for (let i = 0; i < bits.length; i += 8) {
      let v = 0;
      for (let j = 0; j < 8; j++) v = v * 2 + bits[i + j];
      out.push(v);
    }
    return out;
  }

  // Split into blocks, add EC, interleave (data column by column, then EC).
  function interleave(data, version) {
    const nb = BLOCKS[version], ec = EC_PER_BLOCK[version], total = DATA_CW[version];
    const base = Math.floor(total / nb), extra = total % nb;
    const blocks = [];
    let k = 0;
    for (let i = 0; i < nb; i++) {
      const len = base + (i < nb - extra ? 0 : 1);
      const d = data.slice(k, k + len);
      k += len;
      blocks.push({ d, e: rsEncode(d, ec) });
    }
    const out = [];
    for (let i = 0; i <= base; i++) for (const b of blocks) if (i < b.d.length) out.push(b.d[i]);
    for (let i = 0; i < ec; i++) for (const b of blocks) out.push(b.e[i]);
    return out;
  }

  function bchFormat(data) {  // 5 data bits -> 15 bits with BCH(15,5) and the 0x5412 mask
    let rem = data;
    for (let i = 0; i < 10; i++) rem = (rem << 1) ^ ((rem >>> 9) * 0x537);
    return ((data << 10) | rem) ^ 0x5412;
  }

  function bchVersion(version) {  // 6 bits -> 18 bits
    let rem = version;
    for (let i = 0; i < 12; i++) rem = (rem << 1) ^ ((rem >>> 11) * 0x1f25);
    return (version << 12) | rem;
  }

  // Function patterns only (finders, separators, timing, alignment, reserved format and version areas).
  function skeleton(version) {
    const size = version * 4 + 17;
    const mod = Array.from({ length: size }, () => new Array(size).fill(false));
    const fn = Array.from({ length: size }, () => new Array(size).fill(false));
    const set = (x, y, dark) => { mod[y][x] = !!dark; fn[y][x] = true; };

    for (const [cx, cy] of [[3, 3], [size - 4, 3], [3, size - 4]]) {
      for (let dy = -4; dy <= 4; dy++) for (let dx = -4; dx <= 4; dx++) {
        const x = cx + dx, y = cy + dy;
        if (x < 0 || y < 0 || x >= size || y >= size) continue;
        const dist = Math.max(Math.abs(dx), Math.abs(dy));
        set(x, y, dist === 3 || dist <= 1);
      }
    }
    for (let i = 8; i < size - 8; i++) {
      set(i, 6, i % 2 === 0);
      set(6, i, i % 2 === 0);
    }
    const pos = ALIGN[version];
    for (let i = 0; i < pos.length; i++) for (let j = 0; j < pos.length; j++) {
      const corner = (i === 0 && j === 0) || (i === 0 && j === pos.length - 1) || (i === pos.length - 1 && j === 0);
      if (corner) continue;
      for (let dy = -2; dy <= 2; dy++) for (let dx = -2; dx <= 2; dx++) {
        set(pos[i] + dx, pos[j] + dy, Math.max(Math.abs(dx), Math.abs(dy)) !== 1);
      }
    }
    if (version >= 7) {
      const bits = bchVersion(version);
      for (let i = 0; i < 18; i++) {
        const bit = (bits >>> i) & 1;
        const a = size - 11 + (i % 3), b = Math.floor(i / 3);
        set(a, b, bit);
        set(b, a, bit);
      }
    }
    drawFormat(set, size, 0);
    return { size, mod, fn };
  }

  function drawFormat(set, size, mask) {
    const bits = bchFormat(mask);  // level M has format bits 00: data = 0 << 3 | mask
    const bit = i => (bits >>> i) & 1;
    for (let i = 0; i <= 5; i++) set(8, i, bit(i));
    set(8, 7, bit(6));
    set(8, 8, bit(7));
    set(7, 8, bit(8));
    for (let i = 9; i < 15; i++) set(14 - i, 8, bit(i));
    for (let i = 0; i < 8; i++) set(size - 1 - i, 8, bit(i));
    for (let i = 8; i < 15; i++) set(8, size - 15 + i, bit(i));
    set(8, size - 8, true);  // always-dark module
  }

  const MASKS = [
    (x, y) => (x + y) % 2 === 0,
    (x, y) => y % 2 === 0,
    (x, y) => x % 3 === 0,
    (x, y) => (x + y) % 3 === 0,
    (x, y) => (Math.floor(y / 2) + Math.floor(x / 3)) % 2 === 0,
    (x, y) => ((x * y) % 2) + ((x * y) % 3) === 0,
    (x, y) => (((x * y) % 2) + ((x * y) % 3)) % 2 === 0,
    (x, y) => (((x + y) % 2) + ((x * y) % 3)) % 2 === 0,
  ];

  function render(version, codewords, mask) {
    const base = skeleton(version);
    const { size, mod, fn } = base;
    const total = codewords.length * 8;
    let i = 0;
    for (let right = size - 1; right >= 1; right -= 2) {
      if (right === 6) right = 5;  // skip the vertical timing column
      for (let vert = 0; vert < size; vert++) {
        for (let j = 0; j < 2; j++) {
          const x = right - j;
          const upward = ((right + 1) & 2) === 0;
          const y = upward ? size - 1 - vert : vert;
          if (!fn[y][x] && i < total) {
            mod[y][x] = ((codewords[i >>> 3] >>> (7 - (i & 7))) & 1) === 1;
            i++;
          }
        }
      }
    }
    for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) {
      if (!fn[y][x] && MASKS[mask](x, y)) mod[y][x] = !mod[y][x];
    }
    drawFormat((x, y, dark) => { mod[y][x] = !!dark; }, size, mask);
    return mod;
  }

  function penalty(m) {
    const size = m.length;
    let score = 0;
    const runs = (get) => {  // rule 1 (runs of 5+) and rule 3 (finder-like 1:1:3:1:1 with light edges)
      for (let a = 0; a < size; a++) {
        let run = 1;
        const line = [];
        for (let b = 0; b < size; b++) line.push(get(a, b));
        for (let b = 1; b < size; b++) {
          if (line[b] === line[b - 1]) {
            run++;
            if (run === 5) score += 3;
            else if (run > 5) score += 1;
          } else run = 1;
        }
        const pat = [1, 0, 1, 1, 1, 0, 1];
        const ok = (s, p) => p.every((v, k) => (line[s + k] ? 1 : 0) === v);
        for (let s = 0; s + 7 <= size; s++) {
          if (!ok(s, pat)) continue;
          const before = s >= 4 && line.slice(s - 4, s).every(v => !v);
          const after = s + 11 <= size && line.slice(s + 7, s + 11).every(v => !v);
          if (before || after) score += 40;
        }
      }
    };
    runs((a, b) => m[b][a]);  // columns
    runs((a, b) => m[a][b]);  // rows
    for (let y = 0; y < size - 1; y++) for (let x = 0; x < size - 1; x++) {  // rule 2: 2x2 blocks
      const v = m[y][x];
      if (v === m[y][x + 1] && v === m[y + 1][x] && v === m[y + 1][x + 1]) score += 3;
    }
    let dark = 0;
    for (const row of m) for (const v of row) if (v) dark++;
    const total = size * size;
    score += 10 * (Math.ceil(Math.abs(dark * 20 - total * 10) / total) - 1);  // rule 4: balance
    return score;
  }

  function encode(text) {
    const bytes = Array.from(new TextEncoder().encode(String(text)));
    let version = 0;
    for (let v = 1; v <= 10 && !version; v++) {
      const countBits = v < 10 ? 8 : 16;
      const capacity = Math.floor((DATA_CW[v] * 8 - 4 - countBits) / 8);
      if (bytes.length <= capacity) version = v;
    }
    if (!version) throw new RangeError("text too long for the pairing QR code");
    const codewords = interleave(dataCodewords(bytes, version), version);
    let best = null;
    for (let mask = 0; mask < 8; mask++) {
      const modules = render(version, codewords, mask);
      const score = penalty(modules);
      if (!best || score < best.score) best = { score, modules };
    }
    return { version, size: best.modules.length, modules: best.modules };
  }

  const api = { encode, _internal: { rsEncode, rsGenerator, bchFormat, bchVersion, dataCodewords, interleave, EXP, LOG } };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.KoiQR = api;
})(typeof self !== "undefined" ? self : globalThis);
