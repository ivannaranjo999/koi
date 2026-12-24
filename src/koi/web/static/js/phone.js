// ---- Phone dialog (T-477): LAN switch, pair code with QR, paired devices. Only the local page manages devices.
// ---- Phone access (T-163). Header badge from GET /api/lan on every refresh. The controls show
// only on the local page: a phone opens the LAN address, so the switch, pairing and device list stay here.
// Markup: el() for text; the QR is drawn with innerHTML from digits only (never user text).
const LOCAL_PAGE = /^(localhost|127\.0\.0\.1|\[::1\])$/.test(location.hostname);
const LAN = {status:null, devices:null, logins:[], pending:false};  // pending: switched here, applies after a restart
const PHONE = {code:"", until:0, timer:null, timerEl:null, err:"", note:"", ticks:0};
function lanHost(s){ return s && s.url ? s.url.replace(/^https?:\/\//,"") : ""; }
function isoOf(sec){ return sec ? new Date(sec*1000).toISOString() : ""; }  // devices carry epoch seconds
async function loadLan(){
  try{ LAN.status = await api("/api/lan"); }catch(e){ LAN.status = null; }
  if (LOCAL_PAGE && LAN.status && LAN.status.on) await loadLogins();
  renderLanBadge();
}
// Phones that ask to sign in again: their codes show here as soon as they ask.
async function loadLogins(){
  const before = JSON.stringify(LAN.logins);
  try{ LAN.logins = (await api("/api/devices")).logins || []; }catch(e){ LAN.logins = []; }
  if (JSON.stringify(LAN.logins)!==before && $("#phoneDlg").open) redrawPhone();
}
// A phone remembers its id (not a secret), so the pairing page can offer to sign it in again.
async function keepDeviceId(){
  if (LOCAL_PAGE) return;
  try{ const s = await api("/api/session"); if (s.signed_in) localStorage.setItem("koi.device", s.device); }catch(e){}
}
keepDeviceId();
// The mark on the Phone button: the dashboard is (or will be) reachable from the network.
function renderLanBadge(){
  const b = $("#lan"), s = LAN.status, on = !!(s && s.on);
  b.hidden = !on;
  if (!on) return;
  const pending = LAN.pending || s.restart_needed;
  b.textContent = LAN.logins.length ? "sign-in code" : pending ? "after restart" : "on";
  b.title = `LAN: ${pending?"on after a restart":"on"} · ${lanHost(s) || "no private address found"}`;
}
async function setLan(on){
  try{
    const r = await api("/api/lan", {on});
    if (r.restart_needed) LAN.pending = true;
    PHONE.note = on ? "Phone access is on after a restart." : "Phone access is off after a restart.";
    toast(PHONE.note);
    PHONE.err = "";
    await loadLan();
    redrawPhone();
  }catch(e){ PHONE.err = e.message; await loadLan(); redrawPhone(); }
}
function timerText(){
  const left = Math.max(0, Math.ceil((PHONE.until-Date.now())/1000));
  return `Expires in ${Math.floor(left/60)}:${String(left%60).padStart(2,"0")}`;
}
async function makeCode(){
  PHONE.err = "";
  try{
    const r = await api("/api/devices/pair-code", {});
    PHONE.code = r.code; PHONE.until = Date.now() + r.expires_in*1000; PHONE.ticks = 0;
    clearInterval(PHONE.timer); PHONE.timer = setInterval(tickPhone, 1000);
  }catch(e){ PHONE.err = e.message; }
  redrawPhone();
}
function tickPhone(){
  if (!PHONE.code){ clearInterval(PHONE.timer); return; }
  if (Date.now() >= PHONE.until){
    PHONE.code = ""; clearInterval(PHONE.timer); PHONE.err = "The code expired. Make a new one.";
    redrawPhone(); return;
  }
  if (PHONE.timerEl && PHONE.timerEl.isConnected) PHONE.timerEl.textContent = timerText();
  if (++PHONE.ticks % 5 === 0 && $("#phoneDlg").open) loadDevices();  // show a phone as soon as it has paired
}
async function loadDevices(){
  if (!LOCAL_PAGE) return;
  try{ const r = await api("/api/devices"); LAN.devices = r.devices || []; LAN.logins = r.logins || []; }
  catch(e){ LAN.devices = LAN.devices || []; PHONE.err = "Could not load paired phones: " + e.message; }
  redrawPhone();
}
// Errors are shown inside the dialog: a toast would sit behind a modal dialog.
async function revoke(path){
  PHONE.err = PHONE.note = "";
  try{ await api(path, {}); PHONE.note = "Signed out."; }
  catch(e){ PHONE.err = "Could not sign out: " + e.message; }
  await loadDevices();
}
async function revokeOne(d){ if (confirm(`Sign out ${d.label||"this phone"}?`)) await revoke(`/api/devices/${encodeURIComponent(d.id)}/revoke`); }
async function revokeAll(){ if (confirm("Sign out every paired phone?")) await revoke("/api/devices/revoke-all"); }
function qrWrap(text){
  const q = KoiQR.encode(text), n = q.size, pad = 4;
  let d = "";
  for (let y=0; y<n; y++) for (let x=0; x<n; x++) if (q.modules[y][x]) d += `M${x+pad} ${y+pad}h1v1h-1z`;
  const box = el("div",{class:"qr",role:"img","aria-label":"QR code: scan it with the phone camera to open the pairing page"});
  box.innerHTML = `<svg viewBox="0 0 ${n+2*pad} ${n+2*pad}" focusable="false" aria-hidden="true" shape-rendering="crispEdges"><path d="${d}" fill="#000"/></svg>`;
  return box;
}
function deviceTable(list){
  return el("table",{class:"devtab"},
    el("thead",{}, el("tr",{}, ["Name","Last seen","Expires",""].map(t=>el("th",{scope:"col"},t)))),
    el("tbody",{}, list.map(d=>el("tr",{},
      el("td",{}, d.label || "(no name)"),
      el("td",{}, d.last_seen ? relEl(isoOf(d.last_seen)) : ""),
      el("td",{}, fmtTime(isoOf(d.expires))),
      el("td",{}, el("button",{type:"button",class:"danger","data-key":d.id,"aria-label":`Revoke ${d.label||"phone"}`,onclick:()=>revokeOne(d)},"Revoke"))))));
}
function phoneParts(){
  const s = LAN.status, on = !!(s && s.on), url = lanHost(s) ? `${s.url}/pair` : "";
  const parts = [
    ...LAN.logins.map(r=>el("div",{class:"phonelogin",role:"status"}, el("div",{class:"small"}, r.text),
      el("div",{class:"pcode","aria-label":`Sign-in code ${r.code.split("").join(" ")}`}, `${r.code.slice(0,3)} ${r.code.slice(3)}`))),
    el("label",{class:"phonetoggle"}, el("input",{type:"checkbox",id:"phoneToggle",checked:on,onchange:e=>setLan(e.target.checked)}),
      "Open the dashboard to phones on this computer's private network"),
    el("p",{class:"muted small",style:"margin:6px 0 0"}, "Phones on the same Wi-Fi can open the dashboard after pairing. This applies after a restart: the dashboard container is recreated. Paired phones stay paired while it is off."),
  ];
  if (!on) parts.push(el("p",{class:"muted small"}, "Turn it on, then restart koi, to pair a phone."));
  else if (s.restart_needed) parts.push(el("p",{class:"muted small"}, "Phone access starts when koi restarts. Pair a phone after that."));
  else if (!url) parts.push(el("p",{class:"muted small"}, "No private network address was found. Set dashboard_lan_bind to your 192.168.x.x address."));
  else {
    if (PHONE.code){
      PHONE.timerEl = el("div",{class:"muted small",id:"phoneTimer","aria-live":"off"}, timerText());
      parts.push(el("div",{class:"pcode",id:"phoneCode","aria-label":`Pairing code ${PHONE.code.split("").join(" ")}`}, PHONE.code), PHONE.timerEl,
        el("div",{class:"pairrow"}, qrWrap(url),
          el("div",{}, el("div",{class:"small"}, "Scan the code, or open this address on the phone:"), el("p",{style:"margin:6px 0"}, el("code",{},url)),
            el("div",{class:"small muted"}, "Then type the pairing code. It works once."))));
    }
    parts.push(el("button",{type:"button",class:"primary",id:"phonePair",onclick:makeCode}, PHONE.code ? "Make a new code" : "Pair a phone"));
  }
  if (PHONE.err) parts.push(el("div",{class:"err",role:"alert"}, PHONE.err));
  if (PHONE.note) parts.push(el("p",{class:"small",role:"status"}, PHONE.note));
  parts.push(el("h3",{class:"phonesub"},"Paired phones"));
  if (LAN.devices === null) parts.push(el("div",{class:"muted small"},"Loading…"));
  else if (!LAN.devices.length) parts.push(el("div",{class:"muted small"},"No phones are paired."));
  else parts.push(deviceTable(LAN.devices), el("button",{type:"button",class:"danger","data-key":"all",onclick:revokeAll},"Revoke all"));
  return parts;
}
// The "Phone" dialog of the top bar. The LAN page only says where to do this: the server refuses it there (403).
function redrawPhone(){
  const dlg = $("#phoneDlg"), box = $("#phoneBody"), had = box.contains(document.activeElement) ? document.activeElement : null;
  const key = had && (had.dataset.key ? `[data-key="${had.dataset.key}"]` : had.id ? "#"+had.id : "");
  fill(box, ...(LOCAL_PAGE ? phoneParts() : [el("p",{}, "Pairing and signing out phones works on the computer koi runs on. Open the dashboard there.")]));
  if (had && dlg.open) ((key && box.querySelector(key)) || $("#phoneClose")).focus();  // a redraw keeps the keyboard's place
}
async function openPhone(){
  const dlg = $("#phoneDlg");
  PHONE.err = PHONE.note = "";
  redrawPhone();
  if (!dlg.open) dlg.showModal();
  if (!LOCAL_PAGE) return;
  await loadLan(); await loadDevices();
}
$("#phoneBtn").addEventListener("click", openPhone);
$("#phoneClose").addEventListener("click", ()=>$("#phoneDlg").close());
$("#phoneDlg").addEventListener("close", ()=>barFocus("#phoneBtn"));
