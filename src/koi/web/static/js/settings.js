// ---- Settings tab: schema + values from /api/settings and /api/projects/<n>/settings. Secrets are write-only.
const SET = {saved:null, overriding:new Set(), showAll:false, scope:null, data:null, errors:{}, restart:new Set(), cmd:"koi down && koi up"};
const setUrl = scope => scope==="global" ? "/api/settings" : `/api/projects/${scope}/settings`;
function setScopeNow(){
  const projects = (state.overview&&state.overview.projects||[]).map(p=>p.name);
  if (!SET.scope || (SET.scope!=="global" && !projects.includes(SET.scope))) SET.scope = projects.includes(state.selected)?state.selected:"global";
  return SET.scope;
}

async function loadSettings(keepErrors){
  const pane = $("#tab-settings"); const scope = setScopeNow();
  dataTake(scope, null); redrawData();  // the list may have changed in Needs you: never edit or save the old one meanwhile
  try{ SET.data = await api(setUrl(scope)); }catch(e){ pane.replaceChildren(el("div",{class:"empty"},"Can't load settings: "+e.message)); return; }
  SKL.scope = scope; SKL.data = await api(skillsUrl(scope)).catch(e=>({error:e.message}));
  if (scope!=="global") await loadData(scope);
  if (!keepErrors){ SET.errors = {}; SET.saved = null; }
  renderSettings();
}
// a list whose entries may be mappings is shown and saved as a YAML list (JSON is YAML)
function setText(v, type){ return type==="list" && Array.isArray(v) ? JSON.stringify(v) : v===null||v===undefined ? "" : Array.isArray(v) ? v.join(", ") : String(v); }
function setHidden(s){
  const m = SET.data && SET.data.billing_mode;
  return !SET.showAll && !!m && s.applies_to && s.applies_to!=="both" && s.applies_to!==m;
}
function machineField(s){
  const v = s.type==="bool" ? (s.value?"on":"off") : (setText(s.value,s.type)||"none");
  return el("div",{class:"setf"}, el("div",{class:"name"}, s.label||s.key),
    el("div",{class:"ro"}, v, s.is_default?" (default)":""), s.help?el("div",{class:"help"},s.help+(s.readonly?" (read-only here; change it under Machine-wide, applies after a restart)":"")):"",
    el("div",{class:"hint details"}, "Details: ", el("code",{class:"key"},s.key)));
}
// a setting only the person may change, in a terminal: shown as lines, without an input (so Save never sends it)
function readonlyField(s){
  const id = "set-"+s.key.replace(/[^a-z0-9]/gi,"-");
  return el("div",{class:"setf"},
    el("div",{class:"sethd"}, el("div",{class:"name"}, s.label||s.key), s.origin ? originBadge(s, id) : ""),
    s.lines.length ? s.lines.map(l=>el("div",{class:"ro"},l)) : el("div",{class:"ro"},"none"),
    s.key==="data.remote" ? dataFetched() : "", el("div",{class:"help"}, s.help), el("div",{class:"hint details"}, "Details: ", el("code",{class:"key"},s.key), " · read-only here"));
}
function originBadge(s, id){
  const why = s.origin==="detected" ? "koi worked this out from the repo" : "";
  const text = s.origin==="machine-wide" && s.set_in_project!==undefined ? "machine-wide (inherited)" : s.origin;
  return el("span",{class:"badge "+(s.origin==="project"?"ok":""),id:id+"-origin",title:why||null},
    text, why ? el("span",{class:"sr"},": "+why) : "");
}
function setField(s){
  if (s.readonly) return readonlyField(s);
  const id = "set-"+s.key.replace(/[^a-z0-9]/gi,"-");
  const wrap = el("div",{class:"setf","data-key":s.key});
  const err = SET.errors[s.key];
  const describe = [id+"-help"].concat(err?[id+"-err"]:[]).join(" ");
  const ctl = el("div",{class:"ctl"});
  const head = el("div",{class:"sethd"}, el("label",{class:"name",for:id}, s.label||s.key));  // plain words first; the raw key is in Details
  wrap.append(head);
  if (s.secret){
    const status = el("span",{class:"badge "+(s.set?"ok":"warn"),id:id+"-state"}, s.set?"set":"not set");
    const input = el("input",{type:"password",id,autocomplete:"new-password","data-secret":s.key,"aria-describedby":describe,
      placeholder:s.set?"type a new value to replace it":"paste the value",value:""});
    ctl.append(status,input);
    if (s.set) ctl.append(el("button",{type:"button",class:"danger",onclick:()=>{ if (confirm(`Clear ${s.label||s.key}? koi forgets the stored value.`)) saveSettings({[s.key]:""}, [], `${s.key} cleared`); }},"Clear"));
  } else {
    let input;
    if (s.type==="bool"){ input = el("input",{type:"checkbox",id,"aria-describedby":describe}); input.checked = !!s.value; }
    else if (s.type==="enum"){ input = el("select",{id,"aria-describedby":describe}, s.choices.map(c=>{ const o=el("option",{value:c},c); o.selected = c===s.value; return o; })); }
    else if (s.type==="int"||s.type==="float"){ input = el("input",{type:"number",id,step:s.type==="int"?"1":"any",min:s.min,max:s.max,value:setText(s.value,s.type),"aria-describedby":describe}); }
    else { input = el("input",{type:"text",id,value:setText(s.value,s.type),"aria-describedby":describe,autocomplete:"off",spellcheck:"false"}); }
    input.dataset.key = s.key; input.dataset.orig = s.type==="bool" ? String(!!s.value) : setText(s.value,s.type); input.dataset.type = s.type;
    const inherited = !!s.origin && s.set_in_project===false && !SET.overriding.has(s.key);  // project page, value not set here
    if (inherited) input.disabled = true; else if (SET.overriding.has(s.key)) input.dataset.force = "1";
    if (s.origin) head.append(originBadge(s, id));
    if (err) input.setAttribute("aria-invalid","true");
    ctl.append(input);
    if (s.set_in_project===true) ctl.append(el("button",{type:"button",class:"ghost",title:"Remove the value from this project so it follows the machine-wide value",
      onclick:()=>{ SET.overriding.delete(s.key); saveSettings({}, [s.key], `${s.key} now uses the machine-wide value`); }},"use machine-wide value"));
    else if (inherited) ctl.append(el("button",{type:"button",class:"ghost",title:"Edit a value for this project only (starts from the inherited value)",
      onclick:()=>{ SET.overriding.add(s.key); renderSettings(); }},"override for this project"));
    else if (!s.is_default && s.set_in_project===undefined) ctl.append(el("button",{type:"button",class:"ghost",title:"Remove the value from the file so koi uses the default",
      onclick:()=>saveSettings({}, [s.key], `${s.key} reset to default`)},"Reset to default"));
  }
  wrap.append(ctl);
  if (s.help) wrap.append(el("div",{class:"help",id:id+"-help"}, s.help+(s.restart?" (applies after a restart)":"")));
  else wrap.append(el("div",{class:"help",id:id+"-help"}, s.restart?"Applies after a restart.":""));
  const bits = [];
  if (!s.secret){
    bits.push(s.is_default?"default":"default: "+(setText(s.default,s.type)||"none"));
    if (s.min!==null&&s.min!==undefined) bits.push("min "+s.min);
    if (s.max!==null&&s.max!==undefined) bits.push("max "+s.max);
    if (s.type.startsWith("list")) bits.push(s.type==="list"?"a YAML list":"comma-separated");
  }
  wrap.append(el("div",{class:"hint details"}, "Details: ", el("code",{class:"key"},s.key), bits.length?" · "+bits.join(" · "):""));
  if (s.overridden_by && s.overridden_by.length) wrap.append(el("div",{class:"hint",id:id+"-over"},"overridden in project"+(s.overridden_by.length>1?"s":"")+": "+s.overridden_by.join(", ")));
  if (err) wrap.append(el("div",{class:"err",id:id+"-err",role:"alert"},err));
  return wrap;
}
// ---- sections: a project page has one per place (T-426), the machine-wide page one per group
function fieldNodes(items){
  const nodes = []; const fams = new Map();
  for (const s of items){
    if (s.family){ if(!fams.has(s.family)) fams.set(s.family,[]); fams.get(s.family).push(s); } else nodes.push(setField(s));
  }
  for (const [fam, list] of fams){
    const open = list.some(s=>SET.errors[s.key]||!s.is_default);
    const det = el("details",{class:"fam"}, el("summary",{},`${fam} (${list.length})`), list.map(setField)); if (open) det.open = true;
    nodes.push(det);
  }
  return nodes;
}
// a group's help line and rows; skills.roles is a map, shown as the Skills section and never as a text field
function groupBody(g, items){
  const rows = g.id==="skills" ? [skillsSection()] : fieldNodes(items.filter(s=>s.group===g.id && !setHidden(s)));
  return rows.length ? [el("div",{class:"muted small setghelp"},g.help), ...rows] : [];
}
function groupSections(d){
  return d.groups.map(g=>{
    const body = groupBody(g, d.settings);
    return body.length ? el("fieldset",{class:"setg"}, el("legend",{},g.id), body) : null;
  }).filter(Boolean);
}
function placeSections(d){
  return d.places.map(p=>{
    const items = d.settings.filter(s=>s.place===p.id && s.key!=="runner.mounts");  // shown as the data checklist
    const groups = d.groups.filter(g=>items.some(s=>s.group===g.id) || (g.id==="skills" && p.id==="tools"));
    const parts = groups.map(g=>[g, groupBody(g, items)]).filter(([,body])=>body.length);
    // one group only: the place heading is enough (and the git group's help would mislead under Gates or Data)
    const body = parts.flatMap(([g,nodes])=> parts.length>1 ? [el("h4",{class:"setsub"},g.id==="mcp"?"MCP":g.id), ...nodes] : nodes.slice(1));
    // Data: one list from several groups, whose headings (Git, Runner) would mislead here
    if (p.id==="data") body.splice(0, body.length, dataSection(), ...fieldNodes(items.filter(s=>!setHidden(s))));
    return el("fieldset",{class:"setg place","data-sec":p.id}, el("legend",{},p.title),
      body.length ? body : el("div",{class:"muted small setempty"}, p.empty||"none shown"));
  });
}
function renderSettings(){
  const pane = $("#tab-settings"); const d = SET.data; const projects = (state.overview&&state.overview.projects||[]).map(p=>p.name);
  const sw = el("select",{id:"setScope","aria-label":"Settings scope",onchange:e=>{ SET.scope=e.target.value; SET.errors={}; SET.overriding.clear(); loadSettings(); }},
    [["global","Machine-wide"]].concat(projects.map(n=>[n,"Project: "+n])).map(([v,t])=>{ const o=el("option",{value:v},t); o.selected=v===SET.scope; return o; }));
  const bar = el("div",{class:"setbar"}, el("label",{for:"setScope",class:"sr"},"Settings scope"), sw,
    el("span",{class:"grow muted small"}, SET.scope==="global" ? "Applies to every project on this machine." : `Only for ${SET.scope}. Machine-wide values are listed at the bottom.`),
    SET.scope!=="global" && SET.data.billing_mode ? el("label",{class:"setshow"}, el("input",{type:"checkbox",id:"setShowAll",checked:SET.showAll,onchange:e=>{ SET.showAll=e.target.checked; renderSettings(); }}), `Show all (hiding ${SET.data.billing_mode==="api"?"subscription":"API"}-only fields)`) : "",
    el("button",{type:"button",class:"primary",id:"setSave",onclick:()=>saveSettings()},"Save changes"),
    el("div",{class:"setstate"+(SET.saved&&SET.saved.bad?" bad":""),id:"setState",role:"status"}, SET.saved?SET.saved.msg:""));
  const kids = [bar];
  if (SET.restart.size){
    kids.push(el("div",{class:"restart",role:"status"},
      el("b",{},"Restart koi to apply. "), `Changed: ${[...SET.restart].join(", ")}. Run `, el("code",{},d.restart_command||SET.cmd), " in a terminal. koi never restarts by itself."));
  }
  if (SET.errors._) kids.push(el("div",{class:"err",role:"alert"},SET.errors._));
  const errCount = Object.keys(SET.errors).filter(k=>k!=="_").length;
  if (errCount) kids.push(el("div",{class:"err",role:"alert"},`${errCount} setting${errCount>1?"s were":" was"} not saved. Fix the marked fields.`));
  kids.push(...(d.project ? placeSections(d) : groupSections(d)));
  if (d.machine && d.machine.length){
    const mg = el("details",{class:"setg fam",id:"setMachine"}, el("summary",{},`Machine-wide (${d.machine.length}, shared by all projects)`), d.machine.map(machineField));
    mg.append(el("button",{type:"button",class:"ghost",onclick:()=>{ SET.scope="global"; SET.errors={}; loadSettings(); }},"Edit machine-wide settings"));
    kids.push(mg);
  }
  kids.push(el("div",{class:"setfoot"}, el("button",{type:"button",class:"primary",onclick:()=>saveSettings()},"Save changes")));  // second Save at the end of the form
  pane.replaceChildren(...kids);
}
async function saveSettings(extraChanges, reset, okMsg){
  const changes = Object.assign({}, extraChanges||{});
  if (!extraChanges && !reset){
    document.querySelectorAll("#tab-settings [data-key]").forEach(i=>{
      if (!(i instanceof HTMLInputElement || i instanceof HTMLSelectElement)) return;
      const now = i.type==="checkbox" ? String(i.checked) : i.value;
      if (now!==i.dataset.orig || i.dataset.force) changes[i.dataset.key] = i.type==="checkbox" ? i.checked : i.value;
    });
    document.querySelectorAll("#tab-settings [data-secret]").forEach(i=>{ if (i.value!=="") changes[i.dataset.secret] = i.value; });
    if (!Object.keys(changes).length) return toast("Nothing changed.");
  }
  try{
    const r = await api(setUrl(setScopeNow()), {changes, reset:reset||[]});
    SET.errors = {}; SET.overriding.clear(); for (const k of r.restart_needed||[]) SET.restart.add(k);
    SET.data = r.settings; if (r.restart_command) SET.cmd = r.restart_command;
    const msg = r.changed ? (okMsg||"Saved. Restart koi to apply.") : "No change.";
    SET.saved = {msg: r.changed ? "✓ "+msg : msg}; toast(msg);
    renderSettings();
  }catch(e){
    SET.saved = {msg:"Not saved: "+e.message, bad:true};
    if (e.errors){ SET.errors = e.errors; toast(e.message, true); renderSettings();
      const bad = document.querySelector('#tab-settings [aria-invalid="true"]'); if (bad) bad.focus(); }
    else { toast(e.message, true);  // keep what the user typed: update only the status line
      const st = document.getElementById("setState"); if (st){ st.textContent = SET.saved.msg; st.classList.add("bad"); } }
  }
}

// ---- Skills (T-245): which skills each role gets, machine-wide or per project. Saved through the settings endpoint
// (`skills.roles`, the whole map of this scope). Checkboxes carry no data-key, so the generic Save ignores them.
const SKL = {data:null, scope:null};
const skillsUrl = scope => scope==="global" ? "/api/skills" : `/api/projects/${scope}/skills`;
function sameNames(a, b){ return a.length===b.length && [...a].sort().join("\n")===[...b].sort().join("\n"); }
function skillRow(r, k){
  const id = "skr-"+r.name.replace(/[^a-z0-9]/gi,"-");
  const names = [...k.skills.map(s=>s.name), ...r.skills.filter(n=>!k.skills.some(s=>s.name===n))];
  const boxes = names.map(n=>{
    const known = k.skills.some(s=>s.name===n);
    const box = el("input",{type:"checkbox","data-skill":n,"data-role":r.name});
    box.checked = r.skills.includes(n);
    return el("label",{class:"skopt"}, box, el("code",{},n), known?"":el("span",{class:"badge warn"},"not found"));
  });
  const origin = !k.project ? null : r.set_here ? el("span",{class:"badge ok"},"project") : el("span",{class:"badge"},"machine-wide");
  const row = el("div",{class:"skrole","data-skill-row":r.name},
    el("div",{class:"name",id},  el("span",{class:"key"}, r.name), origin ? [" ", origin] : ""),
    el("div",{role:"group","aria-labelledby":id,class:"skopts"}, boxes.length?boxes:el("span",{class:"muted small"},"no skills")));
  if (k.project && r.set_here) row.append(el("button",{type:"button",class:"ghost",title:"Drop this project's list for the role so it follows the machine-wide list",
    onclick:()=>writeSkillRoles([{role:r.name, clear:true}], `${r.name}: now uses the machine-wide list`)},"use machine-wide list"));
  return row;
}
function skillsSection(){
  const k = SKL.data;
  if (!k) return el("div",{class:"help"},"Loading skills…");
  if (k.error) return el("div",{class:"err",role:"alert"},"Can't load skills: "+k.error);
  const list = k.skills.length
    ? el("ul",{class:"sklist"}, k.skills.map(s=>el("li",{}, el("code",{},s.name), " ", el("span",{class:"badge"},s.source), " ",
        el("span",{class:"muted small"},`~${s.approx_tokens} tokens`), s.description?el("div",{class:"help"},s.description):"")))
    : el("div",{class:"help"},"No skills. Add one with koi skill add PATH.");
  const notes = [];
  if (k.unknown && k.unknown.length) notes.push(el("div",{class:"err",role:"alert"},`Assigned but not found: ${k.unknown.join(", ")}. Clear them in the list below or with koi skill assign.`));
  for (const p of k.problems||[]) notes.push(el("div",{class:"err",role:"status"},`Skipped user skill: ${p}`));
  const rows = k.roles.map(r=>skillRow(r, k));
  return el("div",{id:"setSkills"}, list, ...notes, rows.length?rows:el("div",{class:"help"},"No roles yet."),
    el("div",{class:"setbar"}, el("button",{type:"button",class:"primary",id:"skSave",onclick:()=>saveSkillRoles()},"Save skill assignments")),
    el("div",{class:"hint"}, k.project?`Only for ${k.project}. A role with a project list replaces the machine-wide list for that role.`:"Machine-wide lists apply to every project unless a project sets its own for a role."));
}
async function saveSkillRoles(){
  const k = SKL.data; const items = [];
  document.querySelectorAll("#setSkills [data-skill-row]").forEach(row=>{
    const role = row.dataset.skillRow; const cur = k.roles.find(r=>r.name===role);
    const picked = [...row.querySelectorAll("input[data-skill]")].filter(i=>i.checked).map(i=>i.dataset.skill);
    if (!sameNames(picked, cur ? cur.skills : [])) items.push({role, skills:picked});
  });
  if (!items.length) return toast("Nothing changed.");
  await writeSkillRoles(items, "Skill assignments saved.");
}
// One POST per role (POST /api/skills/roles, or /api/projects/<n>/skills/roles): each writes only that key.
async function writeSkillRoles(items, okMsg){
  const scope = SKL.scope;
  const url = scope==="global" ? "/api/skills/roles" : `/api/projects/${scope}/skills/roles`;
  let changed = false;
  try{
    for (const it of items) changed = (await api(url, it)).changed || changed;
    toast(changed ? okMsg : "No change.");
  }catch(e){ toast(e.message, true); }
  finally{ SKL.data = await api(skillsUrl(scope)).catch(e=>({error:e.message})); renderSettings(); }
}

// ---- Workflow tab (T-092): stages of the selected project + role prompt editor. Writes go through the token (api()).
const WF = {project:null, data:null, stages:[], orig:[], errors:[], moveTo:"", role:null, roles:[], roleData:null, roleText:"", diff:null};
const wfUrl = () => `/api/projects/${encodeURIComponent(WF.project)}/workflow`;
const roleUrl = (n, extra) => `/api/projects/${encodeURIComponent(WF.project)}/roles/${encodeURIComponent(n)}${extra||""}`;
