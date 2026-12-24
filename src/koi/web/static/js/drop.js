// ---- Dropped tickets (T-201): "we will not do this". Hidden on the board until asked for; Undrop puts one back.
// In the ticket view: closed at first, so Drop always takes a second step and a reason.
function dropForm(t, run){
  const reason = el("input",{id:"dropReason",maxlength:1000,placeholder:"e.g. nobody needs it any more"});
  const parts = t.open_parts.length ? el("input",{type:"checkbox",id:"dropParts",checked:true}) : null;
  const send = e=>{
    e.preventDefault();
    if (!reason.value.trim()){ toast("Write why it will not be done.", true); reason.focus(); return; }
    run("drop", {reason:reason.value.trim(), parts:!!(parts && parts.checked)});
  };
  return el("details",{class:"sec",id:"dropBox",ontoggle:e=>{ if (e.target.open) reason.focus(); }}, el("summary",{}, "Drop this ticket"),
    el("form",{onsubmit:send},
      el("p",{class:"muted small"}, "It will not be done and leaves the board. Its log, runs and work so far are kept, and Undrop puts it back in Ideas."),
      el("label",{for:"dropReason"}, "Why will it not be done?"), reason,
      parts ? el("label",{class:"chk"}, parts, ` Also drop its open parts (${t.open_parts.join(", ")})`) : null,
      el("div",{class:"row"}, el("button",{class:"fit primary"}, "Drop ticket"))));
}
// The board's filter; nothing while no ticket is dropped. The choice is kept like the one for koi's own tickets.
function droppedFilter(n){
  if (state.showDropped===undefined) state.showDropped = localStorage.getItem("koi.showDropped")==="1";
  if (!n) return null;
  return el("label",{class:"chk"}, el("input",{type:"checkbox",id:"droppedFilter",checked:!!state.showDropped,
    onchange:e=>{ state.showDropped=e.target.checked; localStorage.setItem("koi.showDropped", state.showDropped?"1":"0"); renderProject(true).then(()=>$("#droppedFilter")?.focus()); }}),
    `Show dropped tickets (${n})`);
}
// Needs you: a ticket that depends on a dropped one would wait forever.
function droppedNeedRow(a){
  const base = `/api/projects/${encodeURIComponent(a.project)}/tickets/`, name = a.title || a.ticket;
  const send = async (ticket, verb, body)=>{
    buttons.forEach(b=>{ b.disabled = true; });
    if (!await act(`${base}${encodeURIComponent(ticket)}/${verb}`, body)) buttons.forEach(b=>{ b.disabled = false; });
  };
  const buttons = [
    el("button",{type:"button",class:"primary","aria-label":`Go on without ${a.id}: ${name}`,onclick:()=>send(a.ticket, "without", {ticket:a.id})}, `Go on without ${a.id}`),
    el("button",{type:"button",class:"ghost","aria-label":`Undrop ${a.id}, needed by: ${name}`,onclick:()=>send(a.id, "undrop", {})}, `Undrop ${a.id}`)];
  return el("div",{class:"na step"},
    kindLine("Dropped", a.project, el("span",{class:"tag blk"}, "work waits")),
    titleLink(a.project, a.ticket, name), el("p",{class:"why"}, a.what), blocksLine(a), el("div",{class:"howrow"}, ...buttons));
}
