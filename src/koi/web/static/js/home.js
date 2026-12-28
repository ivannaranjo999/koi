// ---- The idea box (on the Pond), Next and Done today (on Summary) and the new-project question (T-478, T-564).
// Now, usage and Released are summary.js.
const HOME_STAGES_OFF = new Set(["backlog","split","needs_human","paused","done","dropped"]);

// Stage as small progress: one mark per working stage of the workflow, in board order; the plain name beside it.
function stageSteps(d, status){
  const cols = (d.columns||[]).filter(c=>!HOME_STAGES_OFF.has(c.id)), at = cols.findIndex(c=>c.id===status);
  if (at<0) return null;
  return el("div",{class:"meta"},
    el("span",{class:"steps","aria-hidden":"true"}, ...cols.map((c,i)=>el("i",{class:i<=at?"on":null}))),
    el("span",{class:"muted small"}, cols[at].title, el("span",{class:"sr"}, `, step ${at+1} of ${cols.length}`)));
}
function homeItem(d, id, title, ...more){
  return el("li",{"data-row":id}, id ? titleLink(d.name, id, title) : el("span",{class:"ntitle"}, title), ...more);
}
function doneItem(d, t){
  const item = homeItem(d, t.id, t.title, el("div",{class:"meta muted small"}, whenEl(t.at)));
  if (!t.shot) return item;
  return el("li",{class:"done","data-row":t.id},
    el("a",{href:t.shot,target:"_blank",rel:"noopener"}, el("img",{class:"shot",src:t.shot,alt:`Picture of: ${t.title}`,loading:"lazy"})),
    el("div",{}, titleLink(d.name, t.id, t.title), el("div",{class:"meta muted small"}, whenEl(t.at))));
}
// Redraw a list only when it changed, keeping the keyboard where it was.
function homeList(id, rows, data, empty){
  const box = $(id), key = JSON.stringify(data);
  if (box.dataset.shown===key) return;
  box.dataset.shown = key;
  redrawKeeping(box, rows.length ? rows : [el("li",{class:"muted","data-row":"none"}, empty)]);
}
function renderWork(d, snap){
  const running = snap ? snap.running||[] : [];
  // koi names no next ticket while it is stopped or paused: show what is open, so a new project shows its idea.
  const named = snap ? snap.next||[] : [];
  const next = (named.length || running.length ? named
    : (d.tickets||[]).filter(t=>t.status==="planned"||t.status==="backlog").sort(byPriority)).slice(0,3);
  homeList("#nextList", next.map(e=>homeItem(d, e.id || e.ticket, e.title || ((d.tickets||[]).find(t=>t.id === (e.ticket || e.id))||{}).title)), [d.name, next.map(e=>[e.id, e.title])], "Nothing is waiting to start.");
  const done = d.done_today||[];
  homeList("#doneList", done.map(t=>doneItem(d, t)), [d.name, done], "Nothing finished yet today.");
}
function renderHome(o){
  const none = !o.projects.length, create = none || !!state.newProject;
  $("#newProj").hidden = !create; $("#homeCols").hidden = create; $("#ideaForm").hidden = create;
  renderHealth(o);
  const d = !create && state.project && state.project.name===state.selected ? state.project : null;
  const empty = !!d && !(d.tickets||[]).length && !d.closed.total;
  $("#homeEmpty").hidden = !empty;
  if (empty) $("#homeEmpty").textContent = "This project has nothing yet: send your first idea on the Pond and the team starts.";
  if (d) renderWork(d, state.queue);
}

// The idea box.
$("#ideaForm").addEventListener("submit", async e=>{
  e.preventDefault();
  const text = $("#ideaText").value.trim();
  if (!text){ toast("Write the idea first.", true); $("#ideaText").focus(); return; }
  const send = $("#ideaSend"); send.disabled = true;
  const r = await act(`/api/projects/${encodeURIComponent(state.selected)}/ideas`,
    {text, priority:Number($("#ideaPriority").value), kind:$("#ideaBug").checked ? "bug" : "feature"});
  send.disabled = false;
  if (r){ $("#ideaText").value=""; $("#ideaPriority").value="3"; $("#ideaBug").checked=false; }
});
$("#ideaText").addEventListener("keydown", e=>{ if (e.key==="Enter" && (e.ctrlKey||e.metaKey)){ e.preventDefault(); $("#ideaForm").requestSubmit(); } });

// New project: one question and a name proposed from the answer (the person can change it).
const NAME_SKIP = new Set("a an the i we want need to build make create for of with that app tool my our me small simple new every each day daily in on is it or".split(" "));
function proposeName(text){
  const words = text.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g,"").match(/[a-z0-9]+/g) || [];
  return words.filter(w=>!NAME_SKIP.has(w)).slice(0,3).join("-").slice(0,40);
}
let nameTyped = false;
$("#newName").addEventListener("input", ()=>{ nameTyped = !!$("#newName").value.trim(); });
$("#newIdea").addEventListener("input", ()=>{ if (!nameTyped) $("#newName").value = proposeName($("#newIdea").value); });
$("#newForm").addEventListener("submit", async e=>{
  e.preventDefault();
  const idea = $("#newIdea").value.trim(), name = $("#newName").value.trim();
  if (!idea){ toast("Write what you want to build.", true); $("#newIdea").focus(); return; }
  if (!name){ toast("Name the project.", true); $("#newName").focus(); return; }
  const tool = toolChoice("newTool"); if (!tool) return;
  const send = $("#newSend"); send.disabled = true;
  homeNote("");
  const r = await act("/api/projects", {mode:"new", setup:true, name, idea, auto_merge:true, kind:"feature", ...tool});
  if (!r){ send.disabled = false; return; }
  state.creating = r.request; homeNote(r.message);
});
// A message that stays until the person closes it or the next one comes.
function homeNote(text, bad){
  $("#homeNote").replaceChildren(...text ? [el("div",{class:"card homenote"+(bad?" bad":"")}, el("p",{}, text),
    el("button",{type:"button", class:"ghost", "aria-label":"Close this message", onclick:()=>homeNote("")}, "×"))] : []);
}
// koi's answer to the new-project form. The text stays in the form until the project is there; then kAI's panel opens.
function projectCreated(o){
  const r = state.creating && (o.requests||[]).find(x=>x.request===state.creating);
  if (!r) return;
  state.creating = null; $("#newSend").disabled = false; homeNote("");
  if (!r.ok){ seen.add(r.request); homeNote("The project was not created: "+r.message, true); return; }
  state.selected = r.project; state.newProject = false; nameTyped = false;
  $("#newIdea").value = $("#newName").value = ""; resetToolPick("newTool");
  if (!r.no_kai) return kaiShow(true, true, true);
  homeNote(`${r.project} is created and the team starts on your idea. kAI was not opened: ${r.no_kai}.`);
}
// No setup chat: the page says why. A kAI panel without a chat would only cover the page, so it closes; the kAI button opens it again.
function setupFailed(r){
  homeNote(r.message, true);
  if (!kai.open || kai.ws) return;
  const inside = $("#kaiPanel").contains(document.activeElement);
  kaiShow(false);
  if (inside) $("#homeNote button").focus();  // the note sits above every place
}
