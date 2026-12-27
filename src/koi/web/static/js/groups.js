// ---- Board, Split column (T-198): each split idea is one group card with its progress and its parts as chips.
// Which groups there are, their order and the texts "1 of 3 done" and "you: T-75 +1" come from the
// server (`groups`, split_groups.py).
// The board element holds one colour per open group, as `--group-T-7`: the hues are spread over the groups there are, so
// two groups on the board differ. Cards only refer to it, also those of the Done column, which are not drawn again.
function colourGroups(board, groups){
  for (const p of [...board.style]) if (p.startsWith("--group-")) board.style.removeProperty(p);
  groups.map(g=>g.id).sort((a,b)=>ticketNum(a)-ticketNum(b))
    .forEach((id,i)=>board.style.setProperty(`--group-${id}`, `hsl(${Math.round(200+i*137.5)%360} var(--group-sl))`));
}
function groupColour(id){ return `--gc:var(--group-${id},var(--line))`; }  // no open group: the plain line colour
function partOfTag(t){
  return t.parent ? el("span",{class:"tag partof",style:groupColour(t.parent),title:`One part of the split idea ${t.parent}`}, `part of ${t.parent}`) : null;
}
// The groups to show. `d.tickets` may be filtered: a hidden parent hides its group.
function shownGroups(d){
  const ids = new Set(d.tickets.map(t=>t.id));
  return (d.groups||[]).filter(g=>ids.has(g.id));
}
function splitColumn(name, label, d){
  const byId = new Map(d.tickets.map(t=>[t.id, t])), groups = shownGroups(d);
  return el("div",{class:"col","data-st":"split"},
    el("h3",{}, `${label} · ${groups.length} group${groups.length===1?"":"s"} waiting`),
    el("div",{class:"cards","data-st":"split"}, ...groups.map(g=>groupCard(name, g, byId.get(g.id)))));
}
function groupCard(name, g, t){
  const open = (id, attrs, ...kids)=>el("button",{type:"button","data-ticket":id,"data-fk":`group:${g.id}:${id}`,onclick:()=>openTicket(name,id),...attrs}, ...kids);
  return el("div",{class:"tk group",style:groupColour(g.id),role:"group","aria-label":`${g.id} ${t.title}`},
    open(g.id, {class:"t"}, cardTitle(t)),
    g.asking_text ? el("div",{class:"why"}, el("span",{class:"tag warn"}, mark("! "), g.asking_text)) : null,
    g.total ? el("div",{class:"gbar","aria-hidden":"true"}, el("i",{style:`width:${g.done/g.total*100}%`})) : null,
    el("div",{class:"idline"}, el("span",{class:"id"}, g.id), el("span",{class:"gtext"}, g.text)),
    el("div",{class:"chips"}, ...g.parts.map(p=>open(p.id,
      {class:"chip"+(g.asking.includes(p.id)?" asks":""),"data-stage":p.status,title:p.title}, el("b",{}, p.id), " ", stageLabel(p.status)))),
    t.parent ? el("div",{class:"tags"}, partOfTag(t)) : null);
}
