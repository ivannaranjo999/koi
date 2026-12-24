async function refresh(){
  try{
    const o = await api("/api/overview"); state.overview = o;
    if (!state.selected && o.projects.length) state.selected = o.projects[0].name;
    projectCreated(o);
    renderBar(o); renderShellSelect(o);
    renderToolPicks(o);
    for (const r of o.requests||[]) if (!seen.has(r.request)){ seen.add(r.request); if (booted) r.setup ? homeNote(r.message, true) : toast(r.message, !r.ok); }
    booted = true;
    await loadLan();
    await loadNeeds();
    await loadQueue();
    await renderProject();
    renderHome(o);
  }catch(e){ barError("Lost the connection to the dashboard, trying again: "+e.message); }
}
const seen = new Set(); let booted = false;

$("#projPause").addEventListener("click", ()=>{ const p = state.overview.projects.find(x=>x.name===state.selected); act(`/api/projects/${state.selected}/${p.paused?"resume":"pause"}`, p.paused?{force:true}:{}); });
$("#projStop").addEventListener("click", ()=>{ if (confirm(`Stop the running agents of ${state.selected} and pause it?`)) act(`/api/projects/${state.selected}/stop`); });
$("#dClose").addEventListener("click", closeDrawer);
document.addEventListener("keydown", e=>{ if (e.key==="Escape") closeDrawer(); });

applyRoute(false); refresh().then(()=>{ routed = true; const r = parseRoute(); if (r.place!=="home") showTab(r.tab); }); setInterval(refresh, 4000);
