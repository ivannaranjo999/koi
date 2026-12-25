// ---- Board, Done column (T-180): done and dropped tickets, newest closed first, more as you scroll down.
// The column stays in the page across the board's refreshes. A refresh only brings the counts and `rev`; the cards are
// asked for again only when `rev` changed (a ticket was closed, put back or edited), and unchanged cards stay as they are.
const DONE_PAGE = 20, DONE_MAX = 100;  // DONE_MAX: the most the server sends at once (api_closed.MAX_PAGE)
let doneCol = null;

function doneColumn(name, label, closed, hideAuto){
  const key = `${name}|${hideAuto}`;
  if (!doneCol || doneCol.key!==key){ doneCol?.io.disconnect(); doneCol = newDoneColumn(name, key, hideAuto); }
  const c = doneCol, before = c.total;
  c.total = closed.total - (hideAuto ? closed.auto : 0);
  c.title.textContent = label; c.count.textContent = String(c.total);
  c.cards.setAttribute("aria-label", `${label} tickets`);
  if (c.rows.length && c.rev!==closed.rev) loadDone(c, c.rows.length + Math.max(0, c.total - before), true);
  else if (c.failed || !c.rows.length) watchDone(c);
  return c.col;
}
function newDoneColumn(name, key, hideAuto){
  const c = {name, key, hideAuto, rows:[], nodes:new Map(), total:0, rev:null, busy:null, failed:false,
    title:el("span"), count:el("span"), tail:el("div",{class:"muted small more"}), said:el("div",{class:"sr",role:"status"})};
  c.cards = el("div",{class:"cards","data-st":"done",tabindex:0,role:"group",onkeydown:e=>doneTab(c, e)}, c.tail);
  c.col = el("div",{class:"col","data-st":"done"}, el("h3",{}, c.title, c.count), c.cards, c.said);
  c.io = new IntersectionObserver(seen=>{ if (seen.some(s=>s.isIntersecting)) moreDone(c); }, {root:c.cards, rootMargin:"0px 0px 300px 0px"});
  return c;
}
function doneLeft(c){ return c.rows.length < c.total; }
// The end of the list: watched while there is more. Watching anew reports again when it is still in view.
function watchDone(c){
  c.io.unobserve(c.tail);
  c.tail.textContent = c.failed ? "Could not load the tickets, trying again…" : doneLeft(c) ? "Loading more…" : c.total ? "" : "—";
  if (doneLeft(c)) c.io.observe(c.tail);
}
function moreDone(c){ return doneLeft(c) ? loadDone(c, c.rows.length + DONE_PAGE, false) : Promise.resolve(); }
// Load until `want` cards are there; `anew` starts from the top. One load at a time.
function loadDone(c, want, anew){
  if (!c.busy) c.busy = fetchDone(c, want, anew).then(()=>{ c.failed = false; watchDone(c); },
    ()=>{ c.failed = true; watchDone(c); c.io.unobserve(c.tail); })  // the next refresh tries again
    .finally(()=>{ c.busy = null; });
  return c.busy;
}
async function fetchDone(c, want, anew){
  const had = c.rows.length;
  let rows = anew ? [] : [...c.rows], rev = anew ? null : c.rev, total = c.total, restarts = 0;
  do {
    const r = await api(`/api/projects/${c.name}/closed?offset=${rows.length}&limit=${Math.min(DONE_MAX, want - rows.length)}${c.hideAuto?"&auto=0":""}`);
    total = r.total;
    if (rows.length && r.rev!==rev){  // the list moved between two pages: start again, so none is missed or doubled
      if (++restarts>3) throw new Error("the list keeps changing");
      rows = []; rev = null; continue;
    }
    rev = r.rev; rows.push(...r.tickets);
    if (!r.tickets.length) break;
  } while (rows.length < Math.min(want, total));
  Object.assign(c, {rows, rev, total}); c.count.textContent = String(total);
  drawDone(c);
  if (!anew && had && rows.length>had) c.said.textContent = `${rows.length-had} more tickets loaded, ${rows.length} of ${total}.`;
}
// Put the cards in order and leave the ones that did not change alone; the first visible card keeps its place.
function drawDone(c){
  const box = c.cards, top = box.getBoundingClientRect().top, held = document.activeElement?.closest?.("[data-ticket]");
  const heldId = held && box.contains(held) ? held.dataset.ticket : null;
  const first = box.scrollTop>0 ? [...c.nodes.values()].find(n=>n.node.getBoundingClientRect().bottom>top) : null;
  const firstId = first?.node.dataset.ticket, was = first?.node.getBoundingClientRect().top;
  const nodes = new Map();
  for (const t of c.rows){
    const text = JSON.stringify(t), old = c.nodes.get(t.id);
    nodes.set(t.id, old && old.text===text ? old : {text, node:boardCard(c.name, t)});
  }
  for (const [id,n] of c.nodes) if (nodes.get(id)!==n) n.node.remove();
  let at = box.firstChild;
  for (const {node} of nodes.values()){ if (node===at) at = at.nextSibling; else box.insertBefore(node, at); }
  c.nodes = nodes;
  const now = firstId && nodes.get(firstId);
  if (now) box.scrollTop += now.node.getBoundingClientRect().top - was;
  if (heldId && !box.contains(document.activeElement)) (nodes.get(heldId)?.node || box).focus({preventScroll:true});
}
// Tab on the last loaded card goes on to the next one, which may have to be loaded first.
async function doneTab(c, e){
  const last = c.tail.previousElementSibling;
  if (e.key!=="Tab" || e.shiftKey || !last || e.target!==last || c.failed || !doneLeft(c)) return;
  e.preventDefault();
  await moreDone(c);
  const next = last.nextElementSibling;
  if (document.activeElement===last && next && next!==c.tail) next.focus();
}
