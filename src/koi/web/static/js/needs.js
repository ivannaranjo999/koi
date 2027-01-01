// ---- Needs you: one list of everything that waits for the person, answered in place on Summary.
// Sources: gates, held tickets and failed deploys (gates.js, holds.js),
// human steps and data (GET /api/actions) and koi's health alerts. Agent text only goes in through el().
async function loadNeeds(){
  const nq = await loadGates();  // rows drawn outside #needsList; null: unknown
  let list;
  try{ list = (await api("/api/actions")).actions || []; }
  catch(e){ renderNeeds(null, nq, e.message); return; }
  renderNeeds(list, nq);  // the API sorts: what blocks most first
}
// The count sits next to "Needs you" and in the browser tab's title; a change is announced once.
function showNeedsCount(n){
  $("#needsN").textContent = n ? String(n) : "";
  if (n !== showNeedsCount.n) $("#needsSay").textContent = n ? `${n} thing${n===1?" needs":"s need"} you.` : showNeedsCount.n ? "Nothing needs you now." : "";
  showNeedsCount.n = n || 0; setTitle(); drawSentence();
}
// An answered card goes away with the button that was pressed: the keyboard goes on from the heading, not from the top.
function keepNeedsFocus(on){
  if (document.activeElement!==document.body && document.activeElement!==on) return;
  if (on.isConnected && !on.disabled) return on.focus({preventScroll:true});
  $($("#needs").hidden ? "#placeH" : "#needs-h").focus({preventScroll:true});
}
// The section is hidden while there is nothing to do, to read or to report.
function showNeedsSection(){
  const held = $("#needs").contains(document.activeElement);
  $("#needs").hidden = !(showNeedsCount.n || $("#healthList").childElementCount || renderNeeds.error
    || $("#gatesErr").textContent);
  if (held && $("#needs").hidden) $("#placeH").focus({preventScroll:true});
}
function renderNeeds(list, nq, error){
  renderNeeds.error = !!error;
  if (error){ renderNeeds.last = null; showNeedsCount(nq); $("#needsLaterList").replaceChildren(); $("#needsList").replaceChildren(el("p",{class:"muted small"}, "Can't load your open steps: "+error)); showNeedsSection(); return; }
  const key = JSON.stringify(list);
  showNeedsCount(list.length + (nq||0));
  if (key!==renderNeeds.last){  // the page refreshes every 4 s: keep the buttons (and focus) when nothing changed
    renderNeeds.last = key;
    redrawSplit("#needsList", "#needsLaterList", list, a=>{
      const row = a.kind==="data" ? dataNeedRow(a) : a.kind==="rule" ? ruleNeedRow(a) : a.kind==="project_tools" ? toolNeedRow(a) : a.kind==="dropped" ? droppedNeedRow(a) : actionRow(a);
      row.dataset.row = [a.project, a.ticket, a.id].join(" ");
      return row;
    });
  }
  showNeedsSection();
}
// A step only a person can take: Done, or Apply when koi can write the setting itself.
const ACTION_KINDS = {tools:"Agent tools", tests:"Tests on the git host", image:"Language versions"};  // rows of koi itself, without a ticket
function actionRow(a){
  const name = a.title || a.ticket, url = `/api/actions/${encodeURIComponent(a.ticket)}/${encodeURIComponent(a.id)}`;
  const post = async (button, verb, msg) => {
    button.disabled = true;
    if (!await act(`${url}/${verb}`, {project:a.project}, msg)) button.disabled = false;
  };
  const dismiss = a.kind==="tests" || a.kind==="image", word = dismiss ? "Dismiss" : "Done";
  const done = el("button",{type:"button",class:"primary","aria-label":`${word}: ${timeStr(a.what)}`,onclick:e=>post(e.currentTarget, "resolve", dismiss?"Dismissed":"Marked done")}, word);
  const st = a.setting;
  const apply = st && a.can_apply ? el("button",{type:"button",class:"primary","aria-label":`Apply ${st.key} = ${st.value}: ${a.what}`,
    title:`Writes ${st.key} (${st.scope}${st.name?" "+st.name:""}) and marks this done`,onclick:e=>post(e.currentTarget, "apply", "Applied")}, `Apply ${st.key} = ${st.value}`) : null;
  const item = el("div",{class:"na step"},
    kindLine(ACTION_KINDS[a.kind] || "Step for you", a.project, a.blocking ? el("span",{class:"tag blk", title:"the work cannot finish until this is done"}, "work waits") : null),
    el("p",{class:"ntitle"}, ...timeNodes(a.what)),
    ACTION_KINDS[a.kind] ? null : titleLink(a.project, a.ticket, name),
    a.why ? el("p",{class:"why"}, a.why) : null, blocksLine(a));
  if (a.url) item.append(el("p",{}, el("a",{href:a.url,target:"_blank",rel:"noopener noreferrer"}, "Open the failed run")));
  else if (a.how) item.append(el("pre",{class:"how", tabindex:0, "aria-label":`How to do it: ${a.what}`}, a.how),
    el("div",{class:"howrow"}, el("button",{type:"button",class:"ghost small", onclick:()=>copyText(a.how)}, "Copy")));
  item.append(el("div",{class:"howrow"}, apply, done));
  return item;
}
// What blocks something goes to one list, what blocks nothing to a second one further down the page.
function redrawSplit(first, later, list, draw){
  redrawKeeping($(first), list.filter(x=>x.rank<2).map(x=>draw(x)));
  redrawKeeping($(later), list.filter(x=>!(x.rank<2)).map(x=>draw(x)));
}
// The line of every card that says what it blocks and what to do (`needs.impact_line`). The ticket view has its own sentence: no line there.
function blocksLine(x){
  return x.blocks_line ? el("p",{class:"blocks"+(x.rank===0 ? " others" : "")}, x.blocks_line) : null;
}
// The first line of every card: what kind of thing it is, in which project, and any mark.
function kindLine(kind, project, ...marks){
  return el("div",{class:"head"}, el("span",{class:"kind"}, kind), el("span",{class:"muted small"}, project), ...marks);
}
// A ticket is named by its title; the id is only a tooltip. It opens the ticket view.
function titleLink(project, ticket, title){
  return el("a",{class:"ntitle",href:"#",title:ticket,"data-ticket":ticket,onclick:e=>{ e.preventDefault(); openTicket(project, ticket); }}, title || "Open the ticket");
}
// koi health alerts (the last scan) stay visible next to what needs you.
function renderHealth(o){
  const seen = new Map();
  for (const p of o.projects) for (const a of p.health||[]) if (!seen.has(a.text)) seen.set(a.text, p.name);
  const box = $("#healthList"), key = JSON.stringify([...seen]);
  if (box.dataset.shown!==key){
    box.dataset.shown = key;
    box.replaceChildren(...[...seen].map(([text, project])=>el("div",{class:"na health"}, kindLine("koi health", project), el("p",{class:"why"}, ...timeNodes(text)))));
  }
  showNeedsSection();
}
// `say` shows the result; inside a modal dialog pass one that writes there, because a toast sits behind it.
function copyText(text, say=toast){
  if (!navigator.clipboard) return say("Copy is not available here: select the text and copy it.", true);
  navigator.clipboard.writeText(text).then(()=>say("Copied."), ()=>say("Copy failed: select the text and copy it.", true));
}
