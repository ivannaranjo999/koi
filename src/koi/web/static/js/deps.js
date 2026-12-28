// ---- Board place, Dependencies tab: the ticket graph as one column per level.
function renderDeps(name, d){
  const box = $("#tab-deps"); const g = d.deps;
  box.replaceChildren();
  if (!g.nodes.length){ box.append(emptyState("No tickets yet.")); return; }
  const cp = g.critical_path;
  const nDone = g.nodes.filter(n=>n.status==="done").length;
  const cb = el("input",{type:"checkbox",id:"depsShowDone",onchange:e=>{state.depsShowDone=e.target.checked; renderDeps(name,d);}}); cb.checked = !!state.depsShowDone;
  box.append(el("label",{class:"chk"}, cb, ` show done tickets (${nDone} hidden by default)`));
  box.append(el("p",{class:"dgchain"}, cp.length ? `Longest chain of tickets that must finish one after another: ${cp.join(" → ")} (${cp.length} ticket${cp.length===1?"":"s"}; size ${g.critical_effort} of ${g.total_effort} in total, where small=1, medium=2, large=4).` : "Nothing open, so no chain of waiting tickets."));
  if (g.cycles.length) box.append(el("p",{class:"tag warn"}, "Dependency cycle: " + g.cycles.map(c=>c.join(" ↔ ")).join("; ") + " (left out of the path)"));
  const miss = g.nodes.filter(n=>n.missing.length);
  if (miss.length) box.append(el("p",{class:"tag warn"}, "Unknown dependencies: " + miss.map(n=>`${n.id} → ${n.missing.join(", ")}`).join("; ")));
  if (!g.nodes.some(n=>n.depends_on.length || n.missing.length)) box.append(el("p",{class:"muted small"},"No ticket depends on another one."));
  const cols = new Map();
  for (const n of g.nodes){ if (n.status==="done" && !state.depsShowDone || n.status==="dropped") continue; const k = n.level===null ? "cycle" : n.level; if (!cols.has(k)) cols.set(k, []); cols.get(k).push(n); }
  const keys = [...cols.keys()].sort((a,b)=> a==="cycle" ? 1 : b==="cycle" ? -1 : a-b);
  const grid = el("div",{class:"dg"});
  for (const k of keys){
    const col = el("div",{class:"col"}, el("h3",{}, k==="cycle" ? "In a cycle" : k===0 ? "Start (no dependencies)" : `After level ${k-1}`, el("span",{}, String(cols.get(k).length))));
    for (const n of cols.get(k)){
      const open = ()=>openTicket(name, n.id);
      col.append(el("div",{class:"tk"+(n.on_critical?" crit":"")+(n.status==="done"?" done":""),tabindex:0,role:"button",onclick:open,onkeydown:e=>{if(e.key==="Enter")open();}},
        el("div",{class:"t"}, n.title),
        el("div",{class:"idline"}, el("span",{class:"id"}, n.id)),
        el("div",{class:"tags"},
          n.on_critical ? el("span",{class:"tag crit"}, "critical") : null,
          el("span",{class:"tag"}, stageLabel(n.status)),
          n.complexity ? el("span",{class:"tag"}, n.complexity) : null),
        n.blocked_by.length ? el("div",{class:"needs"}, "needs: " + n.blocked_by.join(", ")) : null));
    }
    grid.append(col);
  }
  box.append(grid);
}
