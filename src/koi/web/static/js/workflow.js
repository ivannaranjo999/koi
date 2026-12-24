async function loadWorkflow(){
  const pane = $("#tab-workflow"); WF.project = state.selected;
  if (!WF.project){ pane.replaceChildren(el("div",{class:"empty"},"Select a project first.")); return; }
  try{
    WF.data = await api(wfUrl());
    WF.roles = (await api(`/api/projects/${encodeURIComponent(WF.project)}/roles`)).roles;
  }catch(e){ pane.replaceChildren(el("div",{class:"empty"},"Can't load the workflow: "+e.message)); return; }
  WF.stages = JSON.parse(JSON.stringify(WF.data.stages)); WF.orig = WF.data.stages.map(s=>s.id);
  WF.errors = WF.data.errors||[]; WF.moveTo = "";
  if (!WF.role || !WF.roles.some(r=>r.name===WF.role)) WF.role = WF.roles.length ? WF.roles[0].name : null;
  WF.roleData = null; WF.diff = null;
  try{ WF.health = (await api(`/api/mcp/health?project=${encodeURIComponent(WF.project)}`)).servers; }catch(e){ WF.health = null; }
  if (WF.role){ try{ WF.roleData = await api(roleUrl(WF.role)); WF.roleText = WF.roleData.text; }catch(e){ WF.roleText=""; } }
  renderWorkflow();
}
function wfSel(label, id, value, options, onchange){
  const sel = el("select",{id,onchange:e=>onchange(e.target.value)}, options.map(o=>{ const x=el("option",{value:o},o); x.selected = o===value; return x; }));
  return el("div",{}, el("label",{for:id},label), sel);
}
// Stage tool (T-099): "" = the project's `tool` setting; options from executors (the server's `tools`).
function wfToolSel(st, k){
  const opts = [...new Set([...(WF.data.tools||[]), ...(st.tool ? [st.tool] : [])])];
  const sel = el("select",{id:k+"-tool",onchange:e=>{ st.tool = e.target.value || null; }},
    el("option",{value:""},"project default"), ...opts.map(o=>el("option",{value:o},o)));
  sel.value = st.tool || "";
  return el("div",{}, el("label",{for:k+"-tool"},"Tool"), sel);
}
function wfMove(i, d){ const j=i+d; if (j<0||j>=WF.stages.length) return; [WF.stages[i],WF.stages[j]]=[WF.stages[j],WF.stages[i]]; renderWorkflow(`wf-${WF.stages[j].id}-${d<0?"up":"down"}`); }
// Per-kind fields: Model and Roles only for agent stages; the end stage (done) has no routing fields.
// ready_to_merge's kind follows git.auto_merge (shown read-only, set by the server).
const WF_STD_KINDS = {agent:"an AI works on it", automatic:"koi does it without AI", human:"waits for you", approve:"waits for your OK: you say OK, or answer what to change"};
// Approve stages only: which tickets ask for an OK, and what the person should look at.
function wfApprove(st, k){
  const ta = el("textarea",{id:k+"-checklist",rows:3,placeholder:"one thing to check per line",
    oninput:e=>{ const items = e.target.value.split("\n").map(x=>x.trim()).filter(Boolean); st.checklist = items.length ? items : null; }});
  ta.value = (st.checklist||[]).join("\n");
  return [wfSel("Ask for",k+"-when",st.when||"all",WF.data.whens||["all","design"],v=>st.when=v),
    el("div",{class:"wfcheck"}, el("label",{for:ta.id},"Checklist (shown with the question)"), ta)];
}
function wfStage(st, i){
  const k = "wf-"+st.id; const n = WF.stages.length;
  const targets = WF.stages.map(x=>x.id);
  const derived = st.id==="ready_to_merge";
  const kind = st.kind||"agent";
  const isEnd = st.id==="done";
  const hd = el("div",{class:"hd"}, el("span",{class:"num","aria-hidden":"true"},i+1));
  if (st._new) hd.append(el("input",{id:k+"-id",class:"grow","aria-label":"Stage id (becomes the ticket status)",value:st.id,placeholder:"stage id, e.g. security",
    onchange:e=>{ st.id = e.target.value.trim().replace(/\s+/g,"_"); renderWorkflow(); }}));
  else hd.append(el("strong",{class:"grow"}, st.label || st.title || st.id), el("code",{class:"small"}, st.id));
  hd.append(el("input",{id:k+"-title","aria-label":`Title of stage ${st.id} (used for custom stage ids)`,value:st.title||"",placeholder:"title",style:"max-width:200px",oninput:e=>st.title=e.target.value}));
  const cnt = (WF.data.counts||{})[st.id]; if (cnt && !st._new) hd.append(el("span",{class:"tag"},`${cnt} ticket${cnt>1?"s":""}`));
  hd.append(
    el("button",{type:"button",id:k+"-up",class:"ghost","aria-label":`Move ${st.id} up`,disabled:i===0,onclick:()=>wfMove(i,-1)},"↑"),
    el("button",{type:"button",id:k+"-down",class:"ghost","aria-label":`Move ${st.id} down`,disabled:i===n-1,onclick:()=>wfMove(i,1)},"↓"),
    el("button",{type:"button",class:"danger","aria-label":`Remove stage ${st.id}`,onclick:()=>{ WF.stages.splice(i,1); renderWorkflow("wfAdd"); }},"Remove"));
  const shown = [];
  if (st.description) shown.push(el("div",{class:"small muted"}, st.description));
  const kindCtl = derived
    ? el("div",{}, el("label",{for:k+"-kind"},"Kind"), el("span",{class:"tag",id:k+"-kind"}, kind), el("div",{class:"wfkindhint"}, "set by git.auto_merge in Settings"))
    : wfSel("Kind",k+"-kind",kind,WF.data.kinds,v=>{ st.kind=v;
        if (v!=="agent"){ st.roles=[]; st.model="auto"; st.tools=null; st.max_turns=null; }   // agent-only fields go with the kind
        if (v==="approve"){ st.tool=st.command=st.skills=null; st.mcp=[]; st.when=st.when||"all";
          if (st.on_fail==="needs_human" && targets.includes("in_progress")) st.on_fail="in_progress"; }
        else st.when=st.checklist=null;
        renderWorkflow(k+"-kind"); });
  const fields = [kindCtl];
  if (kind==="agent") fields.push(wfSel("Model",k+"-model",st.model||"auto",WF.data.models,v=>st.model=v));
  if (kind==="agent" || st.id==="planned") fields.push(wfToolSel(st, k));
  if (!isEnd) fields.push(
    wfSel("On pass → ",k+"-pass",st.on_pass,[...targets,"done"].filter((x,j,a)=>a.indexOf(x)===j),v=>st.on_pass=v),
    wfSel("On fail → ",k+"-fail",st.on_fail,[...targets,"needs_human"].filter((x,j,a)=>a.indexOf(x)===j),v=>st.on_fail=v),
    el("div",{}, el("label",{for:k+"-loops"},"Max loops (0 = unlimited)"),
      el("input",{type:"number",id:k+"-loops",min:0,step:1,value:st.max_loops,onchange:e=>st.max_loops=parseInt(e.target.value,10)||0})));
  if (kind==="approve") fields.push(...wfApprove(st, k));
  const grid = el("div",{class:"wfgrid"}, ...fields);
  const kids = [hd, ...shown, grid];
  if (kind==="agent") kids.push(el("fieldset",{class:"wfroles"}, el("legend",{},"Roles (run in this order; kind “agent” only)"),
    ...[...new Set([...(st.roles||[]), ...WF.data.roles])].map(r=>{
      const cb = el("input",{type:"checkbox",id:`${k}-r-${r}`,onchange:e=>{ st.roles = e.target.checked ? [...(st.roles||[]),r] : st.roles.filter(x=>x!==r); }});
      cb.checked = (st.roles||[]).includes(r); return el("label",{for:cb.id},cb,r); })));
  const uses = (st.mcp||[]).map(u=>typeof u==="string"?u:u.server);
  if (uses.length && WF.health) kids.push(el("div",{class:"wfmcp small muted"}, "MCP: ", uses.map(n=>wfMcpDot(n))));
  return el("div",{class:"wfstage",role:"group","aria-label":`Stage ${st.id}`}, ...kids);
}
function wfMcpDot(n){
  const h = WF.health[n] || {colour:"grey"}; const w = ({green:"ok",amber:"slow",red:"down",grey:"never checked"})[h.colour];
  return el("span",{class:"wfmcpd",title:`${n}: ${w}`}, el("span",{class:"dot "+h.colour,"aria-hidden":"true"}), ` ${n} `, el("span",{class:"sr"},w));
}
function wfRemovedOccupied(){
  const keep = new Set(WF.stages.map(s=>s.id));
  return WF.orig.filter(id=>!keep.has(id) && (WF.data.counts||{})[id]);
}
function wfLegend(){
  const leg = WF.data.legend || WF_STD_KINDS;
  return el("dl",{class:"wflegend","aria-label":"Legend"}, Object.entries(leg).flatMap(([kind,text])=>[
    el("dt",{}, el("span",{class:"tag"}, kind)), el("dd",{}, text)]));
}
// Side lanes: where a ticket waits outside the pipeline. Counts come from the API; text explains how a ticket gets there.
const WF_SIDE_WHY = {needs_human:"A stage fails into it, or an agent asks for a decision. Open the ticket to answer.",
  paused:"set aside by you; koi ignores it until you move it back."};
function wfSideLanes(lanes){
  return el("section",{class:"wfside","aria-label":"Side lanes"}, el("h2",{},"Side lanes"),
    el("p",{class:"small muted"},"Not stages: a ticket is here instead of in the pipeline."),
    el("ul",{}, lanes.map(s=>el("li",{}, el("strong",{}, s.label), ` (${s.count} ticket${s.count===1?"":"s"}): ${s.description}. `,
      WF_SIDE_WHY[s.id]||""))));
}
// Released: read-only, after Done. Shown only when work_branch and release_branch differ (server decides `enabled`).
function wfReleased(r){
  const list = (r.unreleased||[]).length ? `Done but not released: ${r.unreleased.join(", ")}.` : "Nothing done is waiting for a release.";
  return el("section",{class:"wfrel","aria-label":"Released step"}, el("h2",{},"Released"),
    el("p",{class:"small muted"}, `Read-only. Done tickets reach ${r.release_branch} from ${r.work_branch} through a release, not through a stage.`),
    el("p",{}, list), el("p",{class:"small muted"}, `Next release check: ${r.next_check}.`));
}
function renderWorkflow(focusId){
  const pane = $("#tab-workflow"); const d = WF.data; const kids = [];
  kids.push(el("p",{class:"muted small"}, `Project ${WF.project}: ${d.source==="default"?"lean pipeline (no workflow: in the project file)":d.source==="preset"?"preset “"+d.preset+"”":"custom stages"}. Stage ids are ticket statuses; tickets pass through the stages in order via “on pass”. The running engine picks the change up live.`));
  const presetSel = el("select",{id:"wfPreset","aria-label":"Load a preset (replaces the stages below, unsaved)"}, el("option",{value:""},"Load a preset…"), d.presets.map(p=>el("option",{value:p},p)));
  presetSel.addEventListener("change",async e=>{ if(!e.target.value) return;
    const name = e.target.value;
    if (!confirm(`Replace the stages below with the “${name}” preset? Nothing is saved until you press Save.`)){ e.target.value=""; return; }
    WF.stages = JSON.parse(JSON.stringify(d.preset_stages[name])); renderWorkflow("wfPreset"); });
  kids.push(el("div",{class:"setbar"}, presetSel, el("span",{class:"grow"}),
    el("button",{type:"button",id:"wfAdd",onclick:()=>{ let n=1; while (WF.stages.some(s=>s.id==="stage_"+n)) n++;
      WF.stages.push({id:"stage_"+n,title:"",kind:"agent",roles:[],model:"auto",on_pass:"done",on_fail:"needs_human",max_loops:3,_new:true}); renderWorkflow(`wf-stage_${n}-id`); }},"Add stage"),
    el("button",{type:"button",class:"primary",id:"wfSave",onclick:saveWorkflow},"Save workflow")));
  kids.push(wfLegend());
  if (WF.errors.length) kids.push(el("ul",{class:"wferrs wferr",role:"alert",id:"wfErrors"}, WF.errors.map(x=>el("li",{},x))));
  const gone = wfRemovedOccupied();
  if (gone.length){
    const n = gone.reduce((a,id)=>a+d.counts[id],0);
    kids.push(el("div",{class:"restart"}, el("label",{for:"wfMove"},`Removing ${gone.join(", ")} leaves ${n} ticket${n>1?"s":""} without a stage. Move them to: `),
      el("select",{id:"wfMove",onchange:e=>WF.moveTo=e.target.value}, el("option",{value:""},"choose a stage…"),
        WF.stages.map(s=>{ const o=el("option",{value:s.id},s.id); o.selected=s.id===WF.moveTo; return o; }))));
  }
  WF.stages.forEach((st,i)=>kids.push(wfStage(st,i)));
  if (d.release && d.release.enabled) kids.push(wfReleased(d.release));
  kids.push(wfSideLanes(d.side_lanes||[]));
  kids.push(el("h2",{style:"margin-top:22px"},"Role prompts"), roleEditor());
  pane.replaceChildren(...kids);
  if (focusId){ const f = document.getElementById(focusId); if (f && !f.disabled) f.focus(); }
}
async function saveWorkflow(){
  const gone = wfRemovedOccupied();
  if (gone.length && !WF.moveTo){ WF.errors = [`Choose where to move the tickets of ${gone.join(", ")}.`]; renderWorkflow("wfMove"); return; }
  const stages = WF.stages.map(({_new,...s})=>s);
  try{
    const r = await api(wfUrl(), {stages, move_to: gone.length?WF.moveTo:undefined});
    WF.data = r.workflow; WF.stages = JSON.parse(JSON.stringify(r.workflow.stages)); WF.orig = r.workflow.stages.map(s=>s.id);
    WF.errors = r.workflow.errors||[]; WF.moveTo = "";
    toast(r.changed ? "Workflow saved."+(r.moved.length?` Moved ${r.moved.join(", ")}.`:"") : "No change."); renderWorkflow();
  }catch(e){
    WF.errors = e.errors && e.errors.length ? e.errors : [e.message]; toast("Not saved: "+(WF.errors[0]), true); renderWorkflow("wfErrors");
    const box = document.getElementById("wfErrors"); if (box){ box.tabIndex=-1; box.focus(); }
  }
}
// Minimal safe markdown: headings, lists, fenced code, `code`, **bold**; everything is built as text nodes.
function mdInline(t){
  const out = []; const re = /(`[^`]+`|\*\*[^*]+\*\*)/g; let last = 0, m;
  while ((m = re.exec(t))){ if (m.index>last) out.push(t.slice(last,m.index));
    out.push(m[0][0]==="`" ? el("code",{},m[0].slice(1,-1)) : el("strong",{},m[0].slice(2,-2))); last = m.index+m[0].length; }
  if (last<t.length) out.push(t.slice(last)); return out;
}
function mdRender(src){
  const root = []; let list = null, code = null, para = [];
  const flush = ()=>{ if (para.length){ root.push(el("p",{},mdInline(para.join(" ")))); para=[]; } list=null; };
  for (const line of src.split("\n")){
    if (line.startsWith("```")){ if (code){ root.push(el("pre",{},code.join("\n"))); code=null; } else { flush(); code=[]; } continue; }
    if (code){ code.push(line); continue; }
    let m;
    if ((m = /^(#{1,3})\s+(.*)$/.exec(line))){ flush(); root.push(el("h"+m[1].length,{},mdInline(m[2]))); }
    else if ((m = /^\s*(?:[-*]|\d+\.)\s+(.*)$/.exec(line))){ if (para.length){ root.push(el("p",{},mdInline(para.join(" ")))); para=[]; }
      if (!list){ list = el("ul",{}); root.push(list); } list.append(el("li",{},mdInline(m[1]))); }
    else if (!line.trim()) flush(); else { if (list) list=null; para.push(line.trim()); }
  }
  if (code) root.push(el("pre",{},code.join("\n"))); flush(); return root;
}
function roleEditor(){
  const box = el("div",{});
  if (!WF.role){ box.append(el("div",{class:"empty"},"No roles.")); return box; }
  const rd = WF.roleData || {kind:"?",has_builtin:false};
  const sel = el("select",{id:"roleSel","aria-label":"Role",onchange:async e=>{
    if (WF.roleData && ta.value!==WF.roleData.text && !confirm("Discard unsaved changes to this role?")){ e.target.value=WF.role; return; }
    WF.role = e.target.value; WF.diff=null;
    try{ WF.roleData = await api(roleUrl(WF.role)); WF.roleText = WF.roleData.text; }catch(x){ toast(x.message,true); } renderWorkflow("roleSel"); }},
    WF.roles.map(r=>{ const o=el("option",{value:r.name},`${r.name} (${r.kind})`); o.selected=r.name===WF.role; return o; }));
  const ta = el("textarea",{id:"roleText","aria-label":`Prompt of role ${WF.role} (markdown)`,spellcheck:"false"}); ta.value = WF.roleText;
  const prev = el("div",{class:"mdprev",id:"rolePrev","aria-label":"Preview","aria-live":"off"}, mdRender(WF.roleText));
  ta.addEventListener("input",()=>{ WF.roleText = ta.value; prev.replaceChildren(...mdRender(ta.value)); });
  const act2 = async (fn)=>{ try{ await fn(); }catch(e){ toast(e.message,true); } };
  const bar = el("div",{class:"setbar"}, sel, el("span",{class:"tag"},rd.kind), el("span",{class:"grow"}),
    el("button",{type:"button",class:"primary",id:"roleSave",onclick:()=>act2(async()=>{
      const r = await api(roleUrl(WF.role), {text:ta.value}); WF.roleData = r.role; WF.roles = r.roles; WF.roleText = r.role.text; WF.diff=null;
      toast("Role saved. Agents use it from their next run."); renderWorkflow("roleSave"); })},"Save role"),
    el("button",{type:"button",id:"roleDiff",onclick:()=>act2(async()=>{ const r = await api(roleUrl(WF.role,"/diff")+""); WF.diff = r; renderWorkflow("roleDiff"); })},"Diff vs built-in"),
    el("button",{type:"button",class:"danger",id:"roleReset",disabled:rd.kind==="built-in",onclick:()=>act2(async()=>{
      if (!confirm(rd.has_builtin ? `Reset ${WF.role} to the built-in prompt? Your override is deleted.` : `${WF.role} is a custom role: resetting DELETES it. Continue?`)) return;
      const r = await api(roleUrl(WF.role,"/reset"), {}); WF.roles = r.roles; WF.diff=null;
      if (r.deleted){ WF.role = WF.roles[0].name; WF.roleData = await api(roleUrl(WF.role)); } else WF.roleData = r.role;
      WF.roleText = WF.roleData.text; toast(r.deleted?"Role deleted.":"Reset to the built-in."); renderWorkflow("roleSel"); })},"Reset to built-in"));
  box.append(bar, el("div",{class:"roled"}, el("div",{}, el("label",{for:"roleText",class:"sr"},"Role prompt"), ta),
    el("div",{}, prev)));
  box.append(el("div",{class:"small muted",style:"margin-top:6px"},"A new custom role: type its name below, then save."),
    el("div",{class:"setbar"}, el("label",{for:"roleNew",class:"sr"},"New custom role name"),
      el("input",{id:"roleNew",placeholder:"new role name (letters, digits, - _)",autocomplete:"off",style:"max-width:260px"}),
      el("button",{type:"button",onclick:()=>act2(async()=>{ const n=$("#roleNew").value.trim(); if(!n) return;
        const r = await api(roleUrl(n), {text:`# ${n}\n\nDescribe what this role does.\n`}); WF.roles=r.roles; WF.role=n; WF.roleData=r.role; WF.roleText=r.role.text; WF.diff=null; renderWorkflow("roleText"); })},"Create")));
  if (WF.diff){
    const pre = el("pre",{class:"diff",id:"roleDiffOut"});
    if (WF.diff.same) pre.textContent = "Same as the built-in (no override).";
    else for (const l of WF.diff.diff.split("\n")) pre.append(el("div",{class:l.startsWith("+")&&!l.startsWith("+++")?"add":l.startsWith("-")&&!l.startsWith("---")?"del":""},l||" "));
    box.append(pre);
  }
  return box;
}
function renderShellSelect(o){
  const sel = $("#projSel"); if (document.activeElement===sel) return;
  const names = o.projects.map(p=>p.name); sel.hidden = sel.parentElement.hidden = !names.length;
  if (sel.dataset.names!==names.join("\n")){ sel.dataset.names = names.join("\n"); sel.replaceChildren(...names.map(n=>el("option",{value:n},n)), el("option",{value:NEW_PROJECT},"+ New project\u2026")); }
  sel.value = state.newProject ? NEW_PROJECT : state.selected||"";
}
$("#projSel").addEventListener("change", e=>selectProject(e.target.value));
function closeDrawer(){
  $("#drawer").classList.remove("open"); state.drawer=null;
  // the page redraws every few seconds: when the title is gone, find the new one of the same ticket
  if (sheetOpener && !document.contains(sheetOpener) && sheetTicket) sheetOpener = document.querySelector(`[data-ticket="${CSS.escape(sheetTicket)}"]`);
  if (sheetOpener && document.contains(sheetOpener) && sheetOpener.focus) sheetOpener.focus();
  sheetOpener = null;
}

function selectProject(name){
  state.newProject = name===NEW_PROJECT;
  if (state.newProject){ go("home"); if (state.overview) renderHome(state.overview); return; }
  state.selected=name; localStorage.setItem("koi.project",name); refresh();
}
const NEW_PROJECT = "__new__";

// ---- MCP tab (T-195): servers + per-stage assignment via /api/mcp*. Secret values are write-only: never rendered, never pre-filled.
const MCP = {project:"", data:null, form:null, error:""};
const mcpQ = () => MCP.project ? `?project=${encodeURIComponent(MCP.project)}` : "";
const mcpBody = b => MCP.project ? {...b, project:MCP.project} : b;
const mcpName = n => `/api/mcp/${encodeURIComponent(n)}`;
const mcpLines = t => t.split("\n").map(x=>x.trim()).filter(Boolean);
const mcpWords = t => t.split(/[\s,]+/).filter(Boolean);
