// ---- One run (T-199): what the agent says and does, live while it runs. The sentences come from koi/feed.py.
// Everything here was written by agents: it only goes in through el() as text nodes.
const FEED_EVERY = 3000;  // ms between two looks at a running agent

function feedRow(i){
  if (i.kind==="say") return el("li",{class:"say"}, ...mdInline(i.text));
  const think = i.kind==="think";  // a thought: one line, the whole of it formatted in its details
  const line = [el("span",{class:"what"}, ...(think ? mdInline(i.text) : [i.text]), i.pending ? "…" : null), i.why ? el("span",{class:"errwhy"}, i.why) : null];
  const cls = `${i.kind}${i.error?" err":""}${i.pending?" now":""}`;
  if (!i.details.length) return el("li",{class:cls}, ...line);
  return el("li",{class:cls}, ...line,
    el("details",{}, el("summary",{"aria-label":`details: ${i.text}`},"details"), think ? mdView(i.details[0]) : el("pre",{tabindex:0}, i.details.join("\n\n"))));
}
// A file the run changed (koi/run_signals.py): its size, and the last lines of its diff in closed details.
function changedRow(f){
  const name = [el("span",{class:"path"}, f.path), f.size ? el("span",{class:"size"}, f.size) : null];
  if (!f.preview.length) return el("li",{}, el("div",{class:"line"}, ...name));
  const kind = {"+":"add","-":"del"};
  return el("li",{}, el("details",{}, el("summary",{}, ...name),
    el("pre",{tabindex:0,"aria-label":f.label}, ...f.preview.map(x=>el("span",{class:kind[x[0]]||"same"}, x+"\n")))));
}
// Only lines that changed are redrawn, so open details, the focus and a text selection survive a refresh.
function drawFeed(list, items, row=feedRow){
  const old = new Map([...list.children].map(li=>[li.dataset.key, li]));
  const seenKeys = new Map();
  const rows = items.map(i=>{
    const n = seenKeys.get(i.id)||0; seenKeys.set(i.id, n+1);  // one event can hold a text and a call
    const key = `${i.id}.${n}`, was = old.get(key), shown = JSON.stringify(i);
    if (was && was.feedShown===shown) return was;
    const li = row(i);
    li.dataset.key = key; li.feedShown = shown;
    const before = was && was.querySelector("details"), now = li.querySelector("details");
    if (before && now){
      now.open = before.open;
      if (before.contains(document.activeElement)) li.feedFocus = document.activeElement.tagName.toLowerCase();
    }
    return li;
  });
  const same = rows.length===list.children.length && rows.every((r,n)=>r===list.children[n]);
  if (same) return;
  rows.forEach((r,n)=>{ if (list.children[n]!==r) list.insertBefore(r, list.children[n]||null); });
  while (list.children.length>rows.length) list.lastChild.remove();
  for (const r of rows) if (r.feedFocus){ r.querySelector(r.feedFocus).focus({preventScroll:true}); delete r.feedFocus; }
}

function watchButton(project, run){
  return run ? el("button",{type:"button",class:"watchlive",onclick:()=>openRun(project, run)}, "Watch live") : null;
}
function openRun(project, r){
  const from = state.drawer;  // opened from a ticket: offer the way back
  const base = `/api/projects/${encodeURIComponent(project)}/runs/${r.id}`;
  const scroller = $("#drawer .bd");
  const phase = el("p",{class:"phase",role:"status"}, "Loading…"), facts = el("div",{class:"tags"});
  const warned = el("div",{class:"tags warned",hidden:true}), told = el("div",{class:"tags told"}), changed = el("ul",{class:"changed","aria-label":"changed files"});
  const list = el("ol",{class:"feed"}), pre = el("pre",{class:"rawfeed",tabindex:0,"aria-label":"raw output"});
  const note = el("p",{class:"muted small"}), shots = el("div",{});
  let raw = false, first = true, live = r.status==="running", timer = 0, asked = 0;
  const rawBtn = el("button",{type:"button",class:"ghost","aria-pressed":"false",onclick:()=>{
    raw = !raw; rawBtn.setAttribute("aria-pressed", String(raw)); list.hidden = raw; pre.hidden = !raw;
    if (raw && !pre.textContent) pre.textContent = "loading…";
    look();
  }}, "Raw");
  const controls = el("div",{class:"runctl",hidden:!live}, ...runButtons(project, r));  // only while it runs
  const newest = el("button",{type:"button",class:"newest",hidden:true,onclick:()=>toEnd()}, "↓ Newest");
  const box = el("div",{class:"runfeed"},
    from ? el("button",{type:"button",class:"ghost",onclick:()=>openTicket(from.project, from.id, {details:true})}, "← Back to the ticket") : null,
    el("div",{class:"runhead"}, phase, controls, rawBtn, warned, facts, told), changed, shots, note, list, pre, newest);
  pre.hidden = true;
  const shown = ()=>document.contains(box) && $("#drawer").classList.contains("open");
  const toEnd = ()=>{ scroller.scrollTop = scroller.scrollHeight; newest.hidden = true; };
  const atEnd = ()=>scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 40;
  async function look(){
    clearTimeout(timer);
    if (!shown()) return;
    const mine = ++asked; let running = true;
    try{
      const [d, t] = await Promise.all([api(`${base}/feed`), raw ? api(`${base}/transcript`) : null]);
      if (mine!==asked || !shown()) return;  // a newer look or another view took over
      running = d.running;
      // Whoever scrolled up stays where they read; at the end the feed follows the newest line.
      const stick = live && (first || atEnd()), height = scroller.scrollHeight;
      first = false; live = running;
      if (phase.textContent!==d.phase) phase.textContent = d.phase;  // read out only when it changes
      phase.classList.toggle("live", running);
      controls.hidden = !running;
      fill(facts, ...d.facts.map(([k,v])=>el("span",{class:"tag"}, el("span",{class:"muted"}, k+" "), v)),
        d.load ? el("span",{class:"tag"}, d.load) : null);
      fill(warned, ...(d.warnings||[]).map(w=>el("span",{class:"tag warn"}, "! "+w.text)));
      warned.hidden = !warned.firstChild;
      const words = d.signals.texts;
      fill(told, ...[words.tests, words.turns, words.context, words.files].filter(Boolean).map(x=>el("span",{class:"tag"}, x)));
      told.hidden = !told.firstChild;
      drawFeed(changed, d.signals.files.map(f=>({...f, id:f.path})), changedRow);
      note.textContent = d.note;
      drawFeed(list, d.items);
      if (t && pre.textContent!==t.text) pre.textContent = t.text;
      if (stick) toEnd();
      else if (running && scroller.scrollHeight>height) newest.hidden = false;
      else if (atEnd()) newest.hidden = true;
    }catch(e){ if (mine!==asked) return; phase.textContent = `Could not load the run: ${e.message}`; }
    if (running && shown()) timer = setTimeout(look, FEED_EVERY);
  }
  fill($("#dBody"), box);
  openSheet(`Run ${r.id} · ${r.role} on ${r.ticket}`);
  state.drawer = null;
  look();
  loadShots(base, shots);
}
async function loadShots(base, box){
  let d; try{ d = await api(`${base}/shots`); }catch(e){ return; }
  if (!d.files || !d.files.length) return;
  const url = f=>`${base}/shots/${encodeURIComponent(f)}`;
  fill(box, el("h2",{},"Screenshots"),
    el("div",{class:"shots"}, ...d.files.map(f=>el("a",{href:url(f),target:"_blank",rel:"noopener",title:f},
      el("img",{src:url(f),alt:f,loading:"lazy"})))));
}
