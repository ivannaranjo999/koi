// "AI tool" of a new or added project: the fields in the new-project form on the Summary
// (#newTool). The choices come from /api/overview `ai_tools`: what the supervisor found on the host.
const LOCAL_TOOL = "local-ai";
const toolPicks = {};
function toolPick(id){
  if (toolPicks[id]) return toolPicks[id];
  const p = {key:"", touched:false};
  p.tool = el("select",{id:id+"Name", "aria-describedby":id+"Hint", onchange:()=>{ p.touched = true; syncToolPick(p); }});
  p.hint = el("div",{id:id+"Hint", class:"muted small"});
  p.model = el("input",{id:id+"Model", required:true, placeholder:"e.g. qwen2.5-coder:14b", autocomplete:"off", spellcheck:"false", oninput:()=>p.model.removeAttribute("aria-invalid")});
  p.url = el("input",{id:id+"Url", type:"url", autocomplete:"off", spellcheck:"false"});
  p.local = el("div",{class:"toolpick", hidden:true},
    el("label",{class:"small"}, "Model on your server (required)", p.model),
    el("label",{class:"small"}, "Server address, as seen from the machine koi runs on", p.url));
  $("#"+id).replaceChildren(el("label",{class:"small"}, "AI tool", p.tool), p.hint, p.local);
  syncToolPick(p);
  return toolPicks[id] = p;
}
// The local-ai fields are off while hidden: a hidden required field would silently block the form's submit.
function syncToolPick(p){
  const off = p.tool.value !== LOCAL_TOOL;
  p.local.hidden = p.model.disabled = p.url.disabled = off;
}
// Called on every refresh: rebuilds only when the offer changed, and never replaces what the person chose or typed.
function renderToolPicks(o){
  const t = o.ai_tools; if (!t) return;
  const key = JSON.stringify(t);
  for (const id of ["newTool"]){
    const p = toolPick(id);
    if (p.key===key || document.activeElement===p.tool) continue;  // an open list must not change under the pointer
    p.key = key;
    const cur = p.tool.value;
    p.tool.replaceChildren(...t.choices.map(n=>el("option",{value:n}, n)));
    p.tool.value = p.touched && t.choices.includes(cur) ? cur : t.default;
    p.hint.textContent = t.detected===null ? "" : t.detected.length ? `Found where koi runs: ${t.detected.join(", ")}.` : "No AI tool found where koi runs.";
    // also the default value, so a proposal does not count as typed text (typedText)
    if (!p.model.value) p.model.value = p.model.defaultValue = t.local.model;
    if (!p.url.value) p.url.value = p.url.defaultValue = t.local.base_url;
    syncToolPick(p);
  }
}
// The request's keys, or null (with a message) when local-ai has no model.
function toolChoice(id){
  const p = toolPick(id), tool = p.tool.value;
  if (!tool) return {};  // the page has no offer yet: koi takes the default
  if (tool!==LOCAL_TOOL) return {tool};
  const model = p.model.value.trim(), url = p.url.value.trim();
  if (!model){ p.model.setAttribute("aria-invalid","true"); p.model.focus(); toast("local-ai needs a model: write its name on your server.", true); return null; }
  return url ? {tool, local_model:model, local_url:url} : {tool, local_model:model};
}
function resetToolPick(id){
  const p = toolPick(id); p.touched = false; p.key = ""; p.model.value = p.url.value = "";
  if (state.overview) renderToolPicks(state.overview);
}
