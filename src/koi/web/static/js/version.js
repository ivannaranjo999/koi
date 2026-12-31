// ---- koi was updated while this tab stayed open: move the tab to the new page.
// The page reloads itself once per new version when nothing can be lost, and comes back to the same place.
// Otherwise a quiet strip under the top bar offers the reload (#updated, css/shell.css).
const PAGE_VERSION = $("#kaiBtn").dataset.v;  // written into the page when it was served
const TRIED_KEY = "koi.updates", PLACE_KEY = "koi.place";  // sessionStorage: each tab has its own
const QUIET_MS = 10000;  // no reload right after a key or a click: the person is in the middle of something
let lastInput = 0, leaving = false;
for (const type of ["pointerdown", "keydown", "wheel", "touchmove"]) document.addEventListener(type, ()=>{ lastInput = Date.now(); }, {capture:true, passive:true});

// The versions this tab reloaded for by itself; null without storage: nothing would stop a loop, so no automatic reload.
function triedVersions(){
  try{ const v = JSON.parse(sessionStorage.getItem(TRIED_KEY) || "[]"); return Array.isArray(v) ? v : []; }
  catch(e){ return null; }
}
function rememberTried(list){
  try{ sessionStorage.setItem(TRIED_KEY, JSON.stringify(list)); return true; }catch(e){ return false; }
}

// Text somebody typed and did not send, in any place. A closed ticket view keeps its old fields: they do not count.
function typedText(){
  const closed = $("#drawer").classList.contains("open") ? null : $("#drawer");
  return [...document.querySelectorAll("textarea,input")].some(f=>!["checkbox","radio"].includes(f.type)
    && !f.closest("#kaiTerm") && !(closed && closed.contains(f)) && f.value.trim() && f.value!==(f.defaultValue||""));
}
// True while a reload could lose something or interrupt the person.
function inUse(){
  const on = document.activeElement;
  return typedText() || kai.open || !!state.newProject || !!state.creating
    || !!document.querySelector("dialog[open]")
    || $("#drawer").classList.contains("open") && !state.drawer  // a run view: only a ticket opens again
    || $("#homeNote").childElementCount > 0  // a message stays until the person closes it
    || [...document.querySelectorAll(".datapick input")].some(b=>!b.checked)  // paths picked, not sent
    || document.hasFocus() && !!on && ["TEXTAREA","INPUT","SELECT"].includes(on.tagName);  // about to type or choose
}

// Called with the version of each answer of the running koi. True: the page is on its way out, draw nothing more.
function followVersion(version){
  if (leaving) return true;
  if (!version) return false;
  if (version===PAGE_VERSION){ fill($("#updated")); return false; }
  const tried = triedVersions();
  if (!tried || tried.includes(version) || inUse()){ showUpdated(); return false; }
  if (Date.now()-lastInput < QUIET_MS) return false;  // looked at again with the next answer
  if (!rememberTried([...tried, version])){ showUpdated(); return false; }
  reloadPage();
  return true;
}
function showUpdated(){
  const box = $("#updated");
  if (box.childElementCount) return;  // drawn once, so the button keeps the keyboard
  fill(box, el("span",{}, "koi was updated"), el("button",{type:"button",class:"fit",onclick:()=>{
    if (!typedText() || confirm("Reload now? The text you typed and did not send is lost.")) reloadPage();
  }}, "Reload"));
}

// ---- the same place after the reload: the address keeps the place and the tab, this keeps the rest
function reloadPage(){
  leaving = true;
  const fold = document.querySelector("#dBody details.details");
  const at = {project:state.selected, ticket:state.drawer, details:!!(fold && fold.open), sheet:$("#drawer .bd").scrollTop,
    page:window.scrollY, board:$("#tab-board").scrollLeft};
  try{ sessionStorage.setItem(PLACE_KEY, JSON.stringify(at)); }catch(e){ /* the address still brings the place back */ }
  location.reload();
}
function takePlace(){
  try{ const at = JSON.parse(sessionStorage.getItem(PLACE_KEY)); sessionStorage.removeItem(PLACE_KEY); return at; }catch(e){ return null; }
}
let cameFrom = takePlace();
if (cameFrom && cameFrom.project) state.selected = cameFrom.project;
// After the first complete refresh, when the lists are drawn.
async function comeBack(){
  const at = cameFrom; cameFrom = null;
  if (!at) return;
  $("#tab-board").scrollLeft = at.board || 0;
  window.scrollTo(0, at.page || 0);
  if (!at.ticket || $("#drawer").classList.contains("open") || document.querySelector("dialog[open]")) return;
  const title = document.querySelector(`[data-ticket="${CSS.escape(at.ticket.id)}"]`);
  if (title) title.focus({preventScroll:true});  // closing the ticket view goes back to it
  await openTicket(at.ticket.project, at.ticket.id, {details:at.details});
  $("#drawer .bd").scrollTop = at.sheet || 0;
}
