async function loadMcp(){
  const pane = $("#tab-mcp"); const projects = (state.overview&&state.overview.projects||[]).map(p=>p.name);
  if (MCP.project && !projects.includes(MCP.project)) MCP.project = "";
  try{ MCP.data = await api("/api/mcp"+mcpQ()); }catch(e){ pane.replaceChildren(el("div",{class:"empty"},"Can't load MCP servers: "+e.message)); return; }
  MCP.health = null; if (MCP.project){ try{ MCP.health = (await api("/api/mcp/health"+mcpQ())).servers; }catch(e){ MCP.health = null; } }
  renderMcp();
}
async function mcpCall(path, body, method, okMsg){
  try{ const r = await api(path, mcpBody(body), method); MCP.data = r; MCP.form = null; toast(okMsg); renderMcp(); return r; }
  catch(e){ toast(e.message, true); return null; }
}
function mcpUsers(name){ return ((MCP.data.stages)||[]).filter(st=>st.servers.some(u=>u.server===name)).map(st=>st.id); }
function renderMcp(){
  const pane = $("#tab-mcp"); const d = MCP.data; const kids = [];
  const projects = (state.overview&&state.overview.projects||[]).map(p=>p.name);
  const sw = el("select",{id:"mcpScope","aria-label":"MCP scope",onchange:e=>{ MCP.project=e.target.value; MCP.form=null; loadMcp(); }},
    [["","Machine-wide"]].concat(projects.map(n=>[n,"Project: "+n])).map(([v,t])=>{ const o=el("option",{value:v},t); o.selected=v===MCP.project; return o; }));
  kids.push(el("div",{class:"setbar"}, el("label",{for:"mcpScope",class:"sr"},"MCP scope"), sw,
    el("span",{class:"grow muted small"}, MCP.project ? `Servers for ${MCP.project}: its own plus the machine-wide ones. New servers are saved for this project only.` : "Servers every project can use. Assign them to workflow stages under a project."),
    el("button",{type:"button",class:"primary",id:"mcpAdd",onclick:()=>{ MCP.form={name:null,def:{transport:"stdio",enabled:true}}; renderMcp(); }},"Add server")));
  if (MCP.form) kids.push(mcpForm(MCP.form));
  if (!d.servers.length && !MCP.form) kids.push(el("div",{class:"empty"},"No MCP servers yet. Add one, or run koi mcp import to offer the ones you already use."));
  for (const s of d.servers) kids.push(mcpCard(s));
  kids.push(el("h2",{},"Stages"));
  if (!MCP.project) kids.push(el("p",{class:"muted small"},"Choose a project above to give its workflow stages access to servers."));
  else if (!d.stages.length) kids.push(el("p",{class:"muted small"},"This project has no workflow stages."));
  else for (const st of d.stages) kids.push(mcpStage(st));
  pane.replaceChildren(...kids);
}
function mcpCard(s){
  const own = !MCP.project || (s.origin.includes("project") && !s.origin.includes("machine-wide")); const used = mcpUsers(s.name);
  const hd = el("div",{class:"hd"}, el("span",{class:"grow"}, s.name));
  if (!s.valid) hd.append(el("span",{class:"mcpbadge bad"},"invalid"));
  else { hd.append(el("span",{class:"mcpbadge"}, s.transport));
    if (s.writes_outside_repo) hd.append(el("span",{class:"mcpbadge warn",title:"Needs your approval per stage"},"⚠ writes outside repo")); }
  const tog = el("label",{class:"setshow"}, el("input",{type:"checkbox",checked:s.enabled,disabled:!s.valid,"aria-label":`Enable ${s.name}`,
    onchange:e=>mcpCall(`${mcpName(s.name)}/${e.target.checked?"enable":"disable"}`,{},"POST",`${s.name} ${e.target.checked?"enabled":"disabled"}.`).then(r=>{ if(!r) renderMcp(); })}), s.enabled?"Enabled":"Disabled");
  hd.append(tog);
  const meta = [];
  if (!s.valid) meta.push(el("div",{class:"wferr"},s.error));
  else {
    if (s.description) meta.push(el("div",{},s.description));
    meta.push(el("div",{class:"meta"}, s.transport==="stdio" ? `Runs: ${[s.command,...s.args].join(" ")}` : `URL: ${s.url}`));
    const sec = [...s.secret_env.map(x=>[x.name,x.set]), ...s.secret_headers.map(x=>[`${x.header} (${x.name})`,x.set])];
    if (sec.length) meta.push(el("div",{class:"meta"},"Secrets: ", sec.map(([n,set],i)=>[i?", ":"", `${n} `, el("span",{class:"mcpbadge "+(set?"ok":"warn")}, set?"set":"not set")])));
  }
  meta.push(el("div",{class:"meta"}, MCP.project ? (used.length ? "Used by stages: "+used.join(", ") : "Not used by any stage") : "Defined machine-wide", s.origin.length&&MCP.project ? ` · from ${s.origin.map(o=>o==="project"?"this project":"machine-wide").join(" + ")}` : ""));
  const acts = el("div",{class:"acts"});
  if (own) acts.append(...(s.valid?[el("button",{type:"button",class:"ghost",onclick:()=>{ MCP.form={name:s.name,def:s}; renderMcp(); $("#mcpForm").scrollIntoView&&$("#mcpForm").scrollIntoView({block:"nearest"}); }},"Edit")]:[]),
    el("button",{type:"button",class:"ghost",onclick:()=>{ if (confirm(`Remove server ${s.name}`+(MCP.project?" from this project's entries":"")+`?`+(used.length?` It is used by stage(s) ${used.join(", ")}: unassign first.`:""))) mcpCall(mcpName(s.name),{},"DELETE",`${s.name} removed.`); }},"Remove"));
  else acts.append(el("span",{class:"muted small"},"Defined machine-wide: edit it there. The switch above overrides only on/off for this project."));
  const hl = mcpHealth(s.name);
  if (hl){ hd.prepend(mcpDot(hl)); meta.push(mcpHealthLine(s.name, hl)); }
  return el("div",{class:"mcpcard"}, hd, meta, acts);
}
function mcpSecRow(box, name, extra, isSet){
  const nm = el("input",{type:"text",class:"sn","aria-label":"Variable name",placeholder:"VARIABLE_NAME",value:name||""});
  const val = el("input",{type:"password",class:"sv",autocomplete:"new-password","aria-label":"Secret value (write-only)",placeholder:isSet?"set: leave blank to keep":"value (write-only)"});
  const kids = [];
  if (extra!==null) kids.push(el("input",{type:"text",class:"sh","aria-label":"Header name",placeholder:"Header",value:extra||""}));
  const row = el("div",{class:"mcpsec"}, ...kids, nm, val, el("button",{type:"button",class:"ghost linkbtn",onclick:()=>row.remove()},"Remove"));
  box.append(row);
}
function mcpForm(f){
  const d = f.def, isNew = f.name===null; const id = x=>"mcpf-"+x;
  const trans = el("select",{id:id("transport")}, ["stdio","http","sse"].map(t=>{ const o=el("option",{value:t},t); o.selected=t===d.transport; return o; }));
  const stdio = el("div",{id:id("stdio")},
    el("label",{for:id("command")},"Command"), el("input",{type:"text",id:id("command"),value:d.command||"",placeholder:"npx"}),
    el("label",{for:id("args")},"Arguments (one per line)"), el("textarea",{id:id("args")}, (d.args||[]).join("\n")),
    el("label",{for:id("env")},"Environment (KEY=value per line, not for secrets)"), el("textarea",{id:id("env")}, Object.entries(d.env||{}).map(([k,v])=>`${k}=${v}`).join("\n")));
  const http = el("div",{id:id("http")},
    el("label",{for:id("url")},"URL"), el("input",{type:"url",id:id("url"),value:d.url||"",placeholder:"server URL ending in /mcp"}),
    el("label",{for:id("headers")},"Headers (Name: value per line, not for secrets)"), el("textarea",{id:id("headers")}, Object.entries(d.headers||{}).map(([k,v])=>`${k}: ${v}`).join("\n")));
  const secEnv = el("div",{id:id("secenv")}), secHdr = el("div",{id:id("sechdr")});
  for (const x of d.secret_env||[]) mcpSecRow(secEnv, x.name, null, x.set);
  for (const x of d.secret_headers||[]) mcpSecRow(secHdr, x.name, x.header, x.set);
  const secEnvBox = el("div",{id:id("secenvbox")}, el("label",{},"Secret environment variables (values are stored in koi's env file, never shown again)"), secEnv,
    el("button",{type:"button",class:"ghost linkbtn",onclick:()=>mcpSecRow(secEnv,"",null,false)},"Add secret variable"));
  const secHdrBox = el("div",{id:id("sechdrbox")}, el("label",{},"Secret headers (header name, variable name, value)"), secHdr,
    el("button",{type:"button",class:"ghost linkbtn",onclick:()=>mcpSecRow(secHdr,"","",false)},"Add secret header"));
  const sync = ()=>{ const t=trans.value; stdio.hidden = t!=="stdio"; secEnvBox.hidden = t!=="stdio"; http.hidden = t==="stdio"; secHdrBox.hidden = t==="stdio"; };
  trans.addEventListener("change", sync);
  const err = el("div",{class:"wferr",id:id("err"),role:"alert"});
  const form = el("form",{class:"mcpform",id:"mcpForm",novalidate:true,onsubmit:async e=>{
    e.preventDefault(); const t = trans.value; const q = x=>$("#"+id(x)).value;
    const body = {transport:t, description:q("desc").trim()||null, enabled:$("#"+id("enabled")).checked, writes_outside_repo:$("#"+id("wor")).checked};
    const secrets = {};
    const rows = (box, hdr)=>{ const out = hdr?{}:[]; for (const r of box.querySelectorAll(".mcpsec")){ const n = r.querySelector(".sn").value.trim(); if (!n) continue;
      const v = r.querySelector(".sv").value; if (v!=="") secrets[n] = v;
      if (hdr) out[r.querySelector(".sh").value.trim()] = n; else out.push(n); } return out; };
    if (t==="stdio"){
      body.command = q("command").trim(); body.args = mcpLines(q("args")); body.url = null; body.headers = null; body.secret_headers = null;
      const env = {}; for (const l of mcpLines(q("env"))){ const i = l.indexOf("="); if (i<1){ err.textContent = `Environment line “${l}” must look like KEY=value.`; return; } env[l.slice(0,i).trim()] = l.slice(i+1); }
      body.env = Object.keys(env).length ? env : null; const se = rows(secEnv,false); body.secret_env = se.length ? se : null;
    } else {
      body.url = q("url").trim(); body.command = null; body.args = null; body.env = null; body.secret_env = null;
      const h = {}; for (const l of mcpLines(q("headers"))){ const i = l.indexOf(":"); if (i<1){ err.textContent = `Header line “${l}” must look like Name: value.`; return; } h[l.slice(0,i).trim()] = l.slice(i+1).trim(); }
      body.headers = Object.keys(h).length ? h : null; const sh = rows(secHdr,true); body.secret_headers = Object.keys(sh).length ? sh : null;
    }
    if (Object.keys(secrets).length) body.secrets = secrets;
    err.textContent = "";
    if (isNew){ body.name = q("name").trim(); for (const k of Object.keys(body)) if (body[k]===null) delete body[k]; }
    try{ const r = await api(isNew?"/api/mcp":mcpName(f.name), mcpBody(body), isNew?"POST":"PUT"); MCP.data = r; MCP.form = null; toast(isNew?"Server added.":"Server saved."); renderMcp(); }
    catch(x){ err.textContent = x.message; toast(x.message, true); }
  }},
    el("h2",{style:"margin-top:0"}, isNew ? "Add MCP server" : `Edit ${f.name}`),
    isNew ? [el("label",{for:id("name")},"Name (lowercase letters, digits, - and _)"), el("input",{type:"text",id:id("name"),autocomplete:"off"})] : null,
    el("label",{for:id("desc")},"Description"), el("input",{type:"text",id:id("desc"),value:d.description||""}),
    el("label",{for:id("transport")},"Transport"), trans, stdio, http, secEnvBox, secHdrBox,
    el("label",{class:"chk"}, el("input",{type:"checkbox",id:id("wor"),checked:!!d.writes_outside_repo}), "Can write outside the repository (a person must approve it for each stage)"),
    el("label",{class:"chk"}, el("input",{type:"checkbox",id:id("enabled"),checked:d.enabled!==false}), "Enabled"),
    err,
    el("div",{class:"row2",style:"margin-top:12px"}, el("button",{type:"submit",class:"primary"},"Save server"),
      el("button",{type:"button",class:"ghost",onclick:()=>{ MCP.form=null; renderMcp(); }},"Cancel")));
  sync(); return form;
}
function mcpStage(st){
  const servers = MCP.data.servers.filter(s=>s.valid && (s.enabled || st.servers.some(u=>u.server===s.name)));
  const rows = servers.map(s=>{
    const cur = st.servers.find(u=>u.server===s.name); const k = `mcps-${st.id}-${s.name}`;
    const cb = el("input",{type:"checkbox",id:k,checked:!!cur,"data-server":s.name});
    const allow = el("input",{type:"text",class:"tools","aria-label":`Allowed tools for ${s.name} in ${st.id}`,placeholder:"allow: all tools",value:(cur&&cur.allow||[]).join(" "),disabled:!cur});
    const deny = el("input",{type:"text",class:"tools","aria-label":`Denied tools for ${s.name} in ${st.id}`,placeholder:"deny: none",value:(cur&&cur.deny||[]).join(" "),disabled:!cur});
    cb.addEventListener("change",()=>{ allow.disabled = deny.disabled = !cb.checked; });
    return el("div",{class:"mcpuse"}, el("label",{class:"chk",for:k}, cb, s.name, s.writes_outside_repo ? el("span",{class:"mcpbadge warn"},"⚠ writes outside repo") : null, s.enabled?null:el("span",{class:"mcpbadge"},"disabled")), allow, deny);
  });
  const save = el("button",{type:"button",class:"primary",onclick:async ()=>{
    const items = []; let need = [];
    for (const r of box.querySelectorAll(".mcpuse")){ const cb = r.querySelector("input[type=checkbox]"); if (!cb.checked) continue;
      const [a, dn] = r.querySelectorAll("input.tools"); const name = cb.dataset.server;
      const it = {server:name}; const al = mcpWords(a.value), de = mcpWords(dn.value); if (al.length) it.allow = al; if (de.length) it.deny = de; items.push(it);
      const s = MCP.data.servers.find(x=>x.name===name); if (s.writes_outside_repo && !(s.approved_stages||[]).includes(st.id)) need.push(name); }
    const body = {stage:st.id, servers:items};
    if (need.length){
      if (!confirm(`${need.join(", ")} can write outside the repository. Allow it for stage “${st.id}”? An agent in that stage could change files outside the project.`)) return;
      body.approve = true; }
    await mcpCall("/api/mcp/assign", body, "PUT", `Stage ${st.id} saved.`);
  }},"Save stage");
  const box = el("div",{}, rows.length ? rows : el("p",{class:"muted small"},"No enabled servers to assign."));
  return el("div",{class:"mcpstage"}, el("div",{class:"hd"}, el("strong",{}, st.id), el("span",{class:"muted small"}, "Tick a server; optional tool lists are space-separated.")), box, el("div",{style:"margin-top:8px"}, save));
}
// ---- health (T-370): dot + latency/tools + last error with hint + "Test now" (polls until checked_at changes)
const MCP_WORD = {green:"ok", amber:"slow", red:"down", grey:"never checked"};
const mcpHealth = n => MCP.health && MCP.health[n];
function mcpDot(h){ return el("span",{class:"mcphealth"}, el("span",{class:"dot "+h.colour,"aria-hidden":"true"}), el("span",{class:"sr"}, MCP_WORD[h.colour])); }
function mcpHealthLine(name, h){
  const kids = [el("span",{class:"mcpword "+h.colour}, MCP_WORD[h.colour])];
  if (h.checked_at){ kids.push(el("span",{class:"muted small"}, ` · ${h.latency_ms==null?"":h.latency_ms+" ms · "}${h.tools==null?"":h.tools+" tools · "}checked ${h.checked_at.replace("T"," ").slice(0,16)}`)); }
  const wait = mcpPolls().has(name);
  if (h.requested && !wait) kids.push(el("span",{class:"muted small"}," · test queued for koi up"));
  const btn = el("button",{type:"button",class:"ghost",id:"mcpTest-"+name,disabled:wait,"aria-live":"polite",onclick:()=>mcpTestNow(name,btn)}, wait?"checking…":"Test now");
  const row = el("div",{class:"meta mcphrow"}, ...kids, btn);
  if (!h.error) return row;
  return el("div",{}, row, el("details",{class:"mcperr"}, el("summary",{},"Last error"), el("div",{class:"wferr"}, `${h.error_kind||"error"}: ${h.error}`), h.hint?el("div",{class:"muted small"},h.hint):null));
}
async function mcpTestNow(name, btn){
  const before = (mcpHealth(name)||{}).checked_at; btn.disabled = true; btn.textContent = "checking…";
  const reset = ()=>{ btn.disabled = false; btn.textContent = "Test now"; };
  try{ const r = await api(`${mcpName(name)}/test`, mcpBody({}), "POST");
    if (r.warning){ toast(r.warning, true); reset(); } else mcpPoll(name, before); }
  catch(e){ toast(e.message, true); reset(); }
}
// Names with a poll running in this page; the button shows "checking…" only for these, never from h.requested alone.
function mcpPolls(){ return MCP.polls || (MCP.polls = new Set()); }
async function mcpPoll(name, before){
  if (mcpPolls().has(name)) return;
  mcpPolls().add(name); let done = false;
  for (let i=0;i<20;i++){
    await new Promise(r=>setTimeout(r,3000));
    try{ MCP.health = (await api("/api/mcp/health"+mcpQ())).servers; }catch(e){ continue; }
    const h = MCP.health[name]; if (!h || (h.checked_at!==before && !h.requested)){ done = true; break; }
  }
  mcpPolls().delete(name);
  if (!done) toast(`No result for ${name} after 60 s. Is koi up running?`, true);
  if ($("#tab-mcp") && !MCP.form) renderMcp();
}
