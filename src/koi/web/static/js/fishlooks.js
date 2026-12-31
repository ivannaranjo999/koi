// ---- What a koi of the pond looks like: the looks, which one an agent gets, and how its colours are painted.
// Everything about a look is here; fish.js only draws the body, fins and tail in these colours.
// base: the body. inks: the patches, in turn. spots: [place along the spine 0..1, side -1..1, length, width].
// fin, rim, eye: for bodies too dark or too close to the water to be seen without (day and night).
const FISH_LOOKS = [
  {name:"red and white", base:"#fbf7ee", inks:["#d8371b"], spots:[[.2,0,.17,.95],[.52,.25,.16,.8],[.8,-.1,.09,.8]]},
  {name:"orange and cream", base:"#e2502a", inks:["#f7e9d4"], spots:[[.06,0,.07,.7],[.62,-.3,.1,.6]]},
  {name:"three colours", base:"#fbf7ee", inks:["#d8371b","#1c2a2c"], spots:[[.12,.1,.12,.8],[.45,-.35,.15,.8],[.33,.6,.07,.5],[.68,.4,.08,.6]]},
  {name:"black and white", base:"#232d35", inks:["#f4f1e8"], spots:[[.13,-.2,.13,.85],[.48,.4,.15,.85],[.78,-.2,.1,.8]],
   fin:"#8fa0a8", rim:"rgba(185,215,225,.55)", eye:"#e9f1ef"},
  {name:"blue-grey and orange", base:"#7e9cb5", inks:["#e8702a","#5d7a96"], spots:[[.08,.7,.09,.55],[.34,-.05,.07,.4],[.46,-.8,.19,.55],[.58,.1,.07,.4],[.52,.8,.17,.5]]},
  {name:"yellow", base:"#f6d83f", inks:["#fce98a"], spots:[[.3,0,.2,.35],[.68,0,.14,.3]]},
  {name:"black, red and white", base:"#2a2627", inks:["#d9391f","#f4f1e8"], spots:[[.14,.2,.14,.95],[.42,-.45,.11,.8],[.62,.25,.15,.85],[.84,-.2,.07,.7]],
   fin:"#c9705c", rim:"rgba(235,190,180,.5)", eye:"#f3e8e4"},
  {name:"pink patches", base:"#fdf4f3", inks:["#e35d8c","#f29ab5"], spots:[[.17,-.15,.14,.85],[.47,.35,.17,.8],[.66,-.4,.1,.65],[.85,.1,.07,.7]]},
  {name:"green patches", base:"#f3f0d8", inks:["#3f8a55","#8fb33d"], spots:[[.16,.2,.13,.8],[.43,-.3,.17,.85],[.7,.3,.11,.75]]},
  {name:"violet and plum", base:"#b7a6d6", inks:["#5b3379","#f6effa"], spots:[[.15,0,.11,.8],[.44,.4,.14,.75],[.68,-.3,.13,.7]]},
  {name:"red cap", base:"#f6f5f0", inks:["#d42a1c"], spots:[[.1,0,.085,.58]], steady:true},
  {name:"jade", base:"#2f9a8f", inks:["#e9f6dc","#14595c"], spots:[[.18,.3,.12,.75],[.47,-.25,.15,.8],[.73,.2,.1,.7]],
   fin:"#7fd0c0", rim:"rgba(190,240,225,.4)"},
  {name:"tangerine and black", base:"#ef8a1d", inks:["#22272a"], spots:[[.19,.35,.11,.7],[.45,-.3,.15,.85],[.73,.2,.11,.75]]},
];
// Rare: metal gold with scales and a few sparks. Not in the list above, so it is never handed out to avoid a twin.
const FISH_GOLD = {name:"golden", gold:true, base:"#dc9d13", inks:["#b26d05"], spots:[[.14,.1,.11,.7],[.55,-.35,.14,.65]],
                   fin:"#f0bd3c", rim:"rgba(112,66,0,.75)"};
const FISH_GOLD_ONE_IN = 40;

// The look a key asks for. Keys end in the run number (project/run): runs that follow each other differ.
// young: work without AI, which is never golden (that one belongs to agents).
function fishOwnLook(key, young){
  const hash = fishHash(key);
  if (!young && fishSeed(hash, 30) < 1 / FISH_GOLD_ONE_IN) return FISH_GOLD;
  const run = /^(.*)\/(\d+)$/.exec(key);
  return FISH_LOOKS[(run ? fishHash(run[1]) + Number(run[2]) : hash) % FISH_LOOKS.length];
}
// taken: the looks of the fish already in the water. A twin takes the next free look while there is one.
function fishLookFor(key, taken, young){
  const own = fishOwnLook(key, young);
  if (own.gold || !taken.has(own)) return own;
  const at = FISH_LOOKS.indexOf(own);
  for (let n = 1; n < FISH_LOOKS.length; n++){
    const look = FISH_LOOKS[(at + n) % FISH_LOOKS.length];
    if (!taken.has(look)) return look;
  }
  return own;
}
// The patches, inside the clipped body. Place, size and edge come from the fish's key: no two fish are copies.
function fishPatches(g, f, angle, w){
  const sp = f.sp, N = sp.length, look = f.look, vary = look.steady ? .2 : 1;
  const own = (n)=>(fishSeed(f.hash, n) - .5) * vary;
  const flip = !look.steady && fishSeed(f.hash, 9) < .5 ? -1 : 1;
  look.spots.forEach((s, i)=>{
    const along = Math.max(0, Math.min(1, s[0] + own(40 + i) * .18));
    const j = Math.round(along * (N - 1)), a = angle(j), c = sp[j], off = s[1] * flip + own(10 + i) * .55;
    const long = s[2] * (1 + own(50 + i) * .5) * N * 13 * f.k, phase = fishSeed(f.hash, 20 + i) * 6;
    g.save(); g.translate(c[0] - Math.sin(a) * off * w, c[1] + Math.cos(a) * off * w); g.rotate(a);
    g.fillStyle = look.inks[i % look.inks.length]; g.beginPath();
    for (let n = 0; n <= 22; n++){
      const t = n / 22 * Math.PI * 2, wobble = 1 + .16 * Math.sin(t * 3 + phase) + .09 * Math.sin(t * 5 + phase / 2);
      g.lineTo(Math.cos(t) * long * wobble, Math.sin(t) * w * s[3] * wobble);
    }
    g.fill(); g.restore();
  });
}
// Metal: a soft broad light along the back and fine scales, each with a bright edge. Inside the clipped body.
function fishMetal(g, f, angle, w){
  const sp = f.sp, sc = f.k;
  g.lineCap = g.lineJoin = "round"; g.strokeStyle = "rgba(255,236,150,.16)";
  for (const width of [1.25, .95, .65, .35]){
    g.lineWidth = w * width; g.beginPath();
    for (let j = 1; j <= 9; j++) g.lineTo(...sp[j]);
    g.stroke();
  }
  // rows half a scale apart, so they overlap like a net; one path per ink
  for (const [ink, shift] of [["rgba(120,70,0,.42)", 0], ["rgba(255,244,185,.6)", 1.1 * sc]]){
    g.strokeStyle = ink; g.lineWidth = sc; g.beginPath();
    for (let row = 0; row < 15; row++){
      const at = 2 + row * .6, j = Math.floor(at), a = angle(j), q = at - j;
      const x = sp[j][0] + (sp[j + 1][0] - sp[j][0]) * q + Math.cos(a) * shift, y = sp[j][1] + (sp[j + 1][1] - sp[j][1]) * q + Math.sin(a) * shift;
      for (const m of row % 2 ? [-.52, -.17, .17, .52] : [-.34, 0, .34]){
        const cx = x - Math.sin(a) * m * w, cy = y + Math.cos(a) * m * w, from = a + Math.PI - 1.15, r = 3.9 * sc;
        g.moveTo(cx + Math.cos(from) * r, cy + Math.sin(from) * r);
        g.arc(cx, cy, r, from, from + 2.3);
      }
    }
    g.stroke();
  }
}
// A few small stars on the golden fish, each dark most of the time. time (s) is null in a still picture: none.
function fishSparks(g, f, time){
  if (time === null) return;
  const sp = f.sp;
  for (let i = 0; i < 4; i++){
    const turn = time / (2.2 + i * .37) + fishSeed(f.hash, 60 + i), part = turn % 1;
    if (part > .34) continue;
    const bright = Math.sin(part / .34 * Math.PI), at = Math.floor(turn) * 7 + i;  // a new place each time
    const j = 1 + i * 3 + Math.floor(fishSeed(f.hash, 70 + at) * 3), p = sp[j], q = sp[j - 1];
    const a = Math.atan2(q[1] - p[1], q[0] - p[0]), off = (fishSeed(f.hash, 90 + at) - .5) * 34 * f.k;
    const r = (2 + 4.5 * bright) * f.k, thin = r * .16;
    g.save(); g.translate(p[0] - Math.sin(a) * off, p[1] + Math.cos(a) * off); g.globalAlpha = bright;
    g.beginPath(); g.moveTo(0, -r);
    for (const [cx, cy, x, y] of [[thin, -thin, r, 0], [thin, thin, 0, r], [-thin, thin, -r, 0], [-thin, -thin, 0, -r]]) g.quadraticCurveTo(cx, cy, x, y);
    g.fillStyle = "#fffdf0"; g.strokeStyle = "rgba(150,90,0,.55)"; g.lineWidth = .8 * f.k; g.stroke(); g.fill(); g.restore();
  }
}
