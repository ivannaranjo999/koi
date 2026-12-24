// kAI panel: a terminal on the right of every page. Open/close, width, state sentences and the WebSocket.
// xterm and the fonts (/vendor/) are loaded on the first open only. Server text goes in with textContent.
const kai = {open:false, term:null, fit:null, ws:null, loading:null, timer:0, tries:0, run:0};
const KAI_KEY = "koi.kai.open", KAI_WIDTH = "koi.kai.width";
const KAI_LIGATURES = ["<!--","===","!==","=>>","<=>","-->","<--","...",":::","==","!=","<=",">=","=>","->","<-","|>","<|","&&","||","::","++","//","/*","*/",":="];
const kaiStore = (k, v) => { try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch (e) {} return null; };
const kaiToggleKey = e => e.ctrlKey && e.shiftKey && !e.altKey && !e.metaKey && e.key.toLowerCase() === "k";

function kaiSay(text, retry){
  $("#kaiMsg").textContent = text;
  $("#kaiRetry").hidden = !retry;
  $("#kaiState").hidden = !text;
}

// ---- width
function kaiWidth(px){
  const max = Math.max(320, innerWidth - 360);
  const w = Math.round(Math.min(max, Math.max(320, px ?? (Number(kaiStore(KAI_WIDTH)) || 480))));
  document.documentElement.style.setProperty("--kai-w", w + "px");
  document.body.classList.toggle("kai-narrow", kai.open && innerWidth - w < 1100);
  const grip = $("#kaiGrip");
  grip.setAttribute("aria-valuemin", "320"); grip.setAttribute("aria-valuemax", String(max)); grip.setAttribute("aria-valuenow", String(w));
  if (px !== undefined) kaiStore(KAI_WIDTH, String(w));
}

// ---- loading xterm and the fonts
function kaiTag(tag, attrs){
  return new Promise((ok, fail) => {
    const node = el(tag, attrs);
    node.onload = ok;
    node.onerror = () => { node.remove(); fail(new Error("load")); };
    document.head.append(node);
  });
}

async function kaiLoad(){
  const src = name => "/vendor/" + name + "?v=" + encodeURIComponent($("#kaiBtn").dataset.v);
  await kaiTag("link", {rel:"stylesheet", href:src("xterm.css")});
  await kaiTag("script", {src:src("xterm.js")});
  await kaiTag("script", {src:src("addon-fit.js")});
  const fonts = [["koi-term", "JetBrainsMono-Regular", "400"], ["koi-term", "JetBrainsMono-Bold", "700"], ["koi-nerd", "NerdSymbols", "400"]];
  // a font that fails to load leaves the system monospace: the terminal still works
  await Promise.all(fonts.map(([family, file, weight]) =>
    new FontFace(family, "url(" + src(file + ".woff2") + ")", {weight}).load().then(f => document.fonts.add(f)).catch(() => {})));
}

// ---- terminal
function kaiTheme(){
  const css = getComputedStyle(document.documentElement);
  const c = name => css.getPropertyValue("--" + name).trim();
  const light = themeNow() === "light";
  const t = {background:c("code"), foreground:c("text"), cursor:c("koi-ink"), cursorAccent:c("code"), selectionBackground:c("ripple"),
    black:c(light ? "text" : "inset"), white:c(light ? "muted" : "text"), brightBlack:c("muted"), brightWhite:c("text")};
  for (const [name, token] of [["red","bad"],["green","ok"],["yellow","warn"],["blue","info"],["magenta","idle"],["cyan","run"]])
    t[name] = t["bright" + name[0].toUpperCase() + name.slice(1)] = c(token);
  return t;
}

// ranges [start, end) that xterm draws as one piece, so the font can join them into a ligature
function kaiJoin(text){
  const out = [];
  for (let i = 0; i < text.length; i++){
    const lig = KAI_LIGATURES.find(l => text.startsWith(l, i));
    if (lig){ out.push([i, i + lig.length]); i += lig.length - 1; }
  }
  return out;
}

function kaiTerminal(){
  const term = new Terminal({allowProposedApi:true, cursorBlink:!matchMedia("(prefers-reduced-motion: reduce)").matches,
    fontFamily:'"koi-term","koi-nerd",ui-monospace,SFMono-Regular,Menlo,monospace', fontSize:innerWidth > 700 ? 17 : 13, scrollback:2000,
    minimumContrastRatio:4.5, theme:kaiTheme()});
  const fit = new FitAddon.FitAddon();
  term.loadAddon(fit);
  term.open($("#kaiTerm"));
  term.textarea.setAttribute("aria-label", "kAI terminal. Press Ctrl+Shift+K to leave it.");
  term.registerCharacterJoiner(kaiJoin);
  term.attachCustomKeyEventHandler(e => !kaiToggleKey(e));  // left to the page's toggle
  const enc = new TextEncoder();
  const send = data => { if (kai.ws && kai.ws.readyState === 1) kai.ws.send(data); };
  term.onData(d => send(enc.encode(d)));
  term.onBinary(d => send(Uint8Array.from(d, ch => ch.charCodeAt(0))));
  term.onResize(kaiSendSize);
  term.parser.registerOscHandler(52, kaiCopy);
  term.registerLinkProvider({provideLinks:(y, done) => done([...kaiLinks(term, y), ...kaiPictures(term, y)])});
  kai.term = term; kai.fit = fit;
  new ResizeObserver(kaiFit).observe($("#kaiTerm"));
}

// Web links on screen row `y` (from 1), opened with Ctrl or Cmd + click. A long link goes on in the next rows: tmux
// draws each row by itself, so a row that is full to its last column is read together with the next one.
function kaiLinks(term, y){
  const buf = term.buffer.active, cols = term.cols;
  const row = n => { const l = buf.getLine(n - 1); return l ? l.translateToString(false).padEnd(cols).slice(0, cols) : " ".repeat(cols); };
  let top = y, end = y;
  while (top > 1 && y - top < 20 && !/\s$/.test(row(top - 1))) top--;
  while (end - y < 20 && !/\s$/.test(row(end))) end++;
  let text = "";
  for (let n = top; n <= end; n++) text += row(n);
  const at = i => ({x:i % cols + 1, y:top + Math.floor(i / cols)});
  return [...text.matchAll(/https?:\/\/[^\s"'<>`│]+/g)].map(m => {
    const url = m[0].replace(/[.,;:!?)\]]+$/, "");
    return {text:url, range:{start:at(m.index), end:at(m.index + url.length - 1)},
      activate:e => { if (e.ctrlKey || e.metaKey) window.open(url, "_blank", "noopener,noreferrer"); }};
  }).filter(l => l.range.start.y <= y && l.range.end.y >= y);
}

// Screenshot paths on screen row `y`: a click or tap shows the picture. Claude wraps a long path itself, with an indent,
// so the rows around `y` are read as one text without the spaces at their edges; `cells` says where each letter is.
function kaiPictures(term, y){
  const buf = term.buffer.active, cells = [];
  let text = "";
  for (let n = Math.max(1, y - 5); n <= y + 5; n++){
    const l = buf.getLine(n - 1);
    if (!l) continue;
    let from = 0, to = term.cols;
    const blank = x => !(l.getCell(x)?.getChars() || "").trim();
    while (from < to && blank(from)) from++;
    while (to > from && blank(to - 1)) to--;
    for (let x = from; x < to; x++){
      text += l.getCell(x)?.getChars() || " ";
      while (cells.length < text.length) cells.push({x:x + 1, y:n});
    }
  }
  return [...text.matchAll(PIC_PATH)].map(m => ({text:m[0], range:{start:cells[m.index], end:cells[m.index + m[0].length - 1]},
    activate:() => picOpen(m[1], m[2], m[3])})).filter(l => l.range.start.y <= y && l.range.end.y >= y);
}

// "c to copy" in the terminal (OSC 52, e.g. the login link): write to the clipboard, never read it
function kaiCopy(data){
  const text = data.slice(data.indexOf(";") + 1);
  if (!text || text === "?" || !navigator.clipboard) return true;
  try { navigator.clipboard.writeText(new TextDecoder().decode(Uint8Array.from(atob(text), ch => ch.charCodeAt(0)))).catch(() => {}); }
  catch (e) { /* not base64 */ }
  return true;
}

function kaiFit(){ if (kai.open && kai.fit && $("#kaiTerm").offsetHeight) kai.fit.fit(); }
function kaiSendSize(){
  if (kai.ws && kai.ws.readyState === 1) kai.ws.send(JSON.stringify({type:"resize", cols:kai.term.cols, rows:kai.term.rows}));
}

// ---- connection
function kaiDrop(){
  clearTimeout(kai.timer);
  kai.run++;  // answers and events of earlier attempts are ignored from now on
  const ws = kai.ws; kai.ws = null;
  if (ws) ws.close();
}

function kaiLater(fn, ms){ clearTimeout(kai.timer); kai.timer = setTimeout(fn, ms); }
function kaiPause(){ return Math.min(30000, 1000 * 2 ** kai.tries++); }

function kaiConnect(){
  const run = kai.run;
  const ws = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/api/kai/ws", ["koi-kai", TOKEN]);
  let since = 0, first = true;
  ws.binaryType = "arraybuffer";
  kai.ws = ws;
  ws.onopen = () => {
    if (run !== kai.run) return;
    since = Date.now();
    kaiSay("");
    kai.term.reset();
    kaiFit(); kaiSendSize();
  };
  ws.onmessage = e => {
    if (run !== kai.run || typeof e.data === "string") return;
    kai.term.write(new Uint8Array(e.data));
    if (first){ first = false; kaiSendSize(); }
  };
  ws.onclose = e => {
    if (run !== kai.run) return;
    kai.ws = null;
    if (e.code === 1000) return kaiShow(false, $("#kaiPanel").contains(document.activeElement));  // /exit; opening it continues the chat
    if (since && Date.now() - since > 5000) kai.tries = 0;
    const ms = kaiPause();
    kaiSay("Connection to kAI lost. Trying again in " + Math.round(ms / 1000) + " s.", true);
    kaiLater(async () => { await refreshToken(); kaiCheck(run); }, ms);
  };
}

// state -> the sentence shown, with the next step
function kaiSentence(v){
  const msg = timeStr(v.message || "");
  if (v.state === "starting") return "Starting: " + (msg || "kAI is starting") + ". The first start can take a few minutes.";
  if (v.state === "error") return "kAI could not start: " + (msg || "unknown error") + ". Fix that, then press Try again.";
  if (v.state === "unavailable") return "Unavailable: " + (msg || "this dashboard cannot reach kAI's terminal: use `koi chat`") + ".";
  return "Stopped: " + (msg || "kAI is not running") + ". Press Try again to start it.";
}

async function kaiCheck(run, view){
  if (run !== kai.run) return;
  try { view = view || await api("/api/kai"); }
  catch (e) {
    if (run !== kai.run) return;
    kaiSay("The dashboard does not answer: " + e.message + ". Trying again.", true);
    return kaiLater(() => kaiCheck(run), kaiPause());
  }
  if (run !== kai.run) return;
  if (view.state === "ready") return kaiConnect();
  kaiSay(kaiSentence(view), view.state !== "starting");
  if (view.state !== "unavailable") kaiLater(() => kaiCheck(run), view.state === "starting" ? 2000 : kaiPause());
}

// `watch`: koi is starting kAI already (a new project), so only look, do not ask again.
async function kaiStart(watch){
  kaiDrop();
  kai.tries = 0;
  const run = kai.run;
  kaiSay("Starting kAI…");
  try {
    kai.loading = kai.loading || kaiLoad();
    await kai.loading;
    if (run !== kai.run) return;
    if (!kai.term) kaiTerminal();
  } catch (e) {
    kai.loading = null;
    return kaiSay("The terminal could not be loaded. Check that the dashboard runs, then press Try again.", true);
  }
  let view;
  try { view = await (watch ? api("/api/kai") : api("/api/kai/open", {})); }
  catch (e) { if (run === kai.run) kaiSay("kAI could not be opened: " + e.message + ". Press Try again.", true); return; }
  kaiCheck(run, view);
}

// ---- open and close
function kaiShow(open, focus, watch){
  kai.open = open;
  kaiStore(KAI_KEY, open ? "1" : "0");
  $("#kaiPanel").hidden = !open;
  $("#kaiBtn").setAttribute("aria-expanded", String(open));
  document.body.classList.toggle("kai-open", open);
  kaiWidth();
  if (!open){ kaiDrop(); if (focus) $("#kaiBtn").focus(); return; }
  kaiStart(watch).then(() => { if (focus && kai.open && kai.term) kai.term.focus(); });
  if (focus) (kai.term ? kai.term : $("#kaiClose")).focus();
}

$("#kaiBtn").addEventListener("click", () => kaiShow(!kai.open, true));
$("#kaiClose").addEventListener("click", () => kaiShow(false, true));
$("#kaiRetry").addEventListener("click", () => kaiStart());
document.addEventListener("keydown", e => {
  if (!kaiToggleKey(e)) return;
  e.preventDefault(); e.stopPropagation();
  kaiShow(!kai.open, true);
}, true);
// keys typed in the terminal stay there: dashboard shortcuts must not fire
$("#kaiTerm").addEventListener("keydown", e => e.stopPropagation());
$("#kaiGrip").addEventListener("pointerdown", e => {
  e.preventDefault();
  const grip = e.currentTarget;
  grip.setPointerCapture(e.pointerId);
  grip.onpointermove = m => kaiWidth(innerWidth - m.clientX);
  grip.onlostpointercapture = () => { grip.onpointermove = null; };
});
$("#kaiGrip").addEventListener("keydown", e => {
  const step = {ArrowLeft:20, ArrowRight:-20}[e.key];
  if (!step) return;
  e.preventDefault();
  kaiWidth($("#kaiPanel").offsetWidth + step);
});
window.addEventListener("resize", () => kaiWidth());
const kaiRetheme = () => { if (kai.term) kai.term.options.theme = kaiTheme(); };
new MutationObserver(kaiRetheme).observe(document.documentElement, {attributes:true, attributeFilter:["data-theme"]});
matchMedia("(prefers-color-scheme: light)").addEventListener("change", kaiRetheme);
if (kaiStore(KAI_KEY) === "1") kaiShow(true, false);  // a reload reattaches
