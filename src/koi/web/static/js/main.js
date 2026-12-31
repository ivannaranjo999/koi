async function refresh(){
  try{
    const o = await api("/api/overview");
    if (followVersion(o.version)) return;
    state.overview = o;
    if (!state.selected && o.projects.length) state.selected = o.projects[0].name;
    projectCreated(o);
    renderBar(o); renderShellSelect(o);
    renderToolPicks(o);
    for (const r of o.requests||[]) if (!seen.has(r.request)){ seen.add(r.request); if (booted) r.setup ? setupFailed(r) : saysItself(r) || toast(r.message, !r.ok); }
    booted = true;
    await loadLan();
    await loadNeeds();
    await loadQueue();
    await renderProject();
    renderHome(o);
    await loadPond();
    renderSummary(o);
    await comeBack();
  }catch(e){ barError("Lost the connection to the dashboard, trying again: "+e.message); }
}
const seen = new Set(); let booted = false;
// A start of kAI that went well needs no toast: the kAI panel says how far it is, and a toast covers the terminal.
const saysItself = r => r.ok && r.request.endsWith("-kai_start.json");

$("#projStop").addEventListener("click", ()=>{ if (confirm(`Stop the running agents of ${state.selected} and pause it?`)) act(`/api/projects/${state.selected}/stop`); });
$("#dClose").addEventListener("click", closeDrawer);
document.addEventListener("keydown", e=>{ if (e.key==="Escape") closeDrawer(); });

applyRoute(false); refresh(); setInterval(refresh, 4000);
