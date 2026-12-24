// ---- Old pages (T-480): History, Models, Runs overhead and Maintenance. "Remove the old pages" deletes this file.
async function renderHistory(name){
  let h; try{ h = await api(`/api/projects/${name}/history`); }catch(e){ return; }
  const box = $("#tab-history");
  if (state.seenFor!==name){ state.seenFor=name; state.seenCommits=null; }
  const first = state.seenCommits==null; const seenSet = state.seenCommits || new Set();
  const info = el("div",{class:"tags",style:"margin-bottom:8px"},
    el("span",{class:"tag"}, h.source==="git" ? "live" : (h.updated ? el("span",{}, "updated ", relEl(h.updated)) : "no snapshot")),
    ...(h.work&&h.work.ahead!=null ? [el("span",{class:"tag"}, `${h.work.branch}: ${h.work.ahead} ahead / ${h.work.behind} behind ${h.work.release}`)] : []),
    ...(h.inflight||[]).map(b=>el("span",{class:"tag"}, `${b.name} @ ${b.sha.slice(0,7)}`)),
    ...(h.tags||[]).slice(-8).map(t=>el("span",{class:"tag"}, `🏷 ${t.name}`)));
  const warn = h.note ? el("div",{class:"empty"}, h.note) : null;
  if (!h.commits.length){ box.replaceChildren(...[info, emptyState(h.note || "No commits yet.", true)].slice(h.source==="none"?1:0)); state.seenCommits=seenSet; return; }
  const tr = [];
  for (const c of h.commits){
    const fresh = !first && !seenSet.has(c.sha); seenSet.add(c.sha);
    tr.push(el("tr",{class:fresh?"fresh":"",tabindex:0,role:"button",onclick:()=>openCommit(name,c.sha),onkeydown:e=>{if(e.key==="Enter")openCommit(name,c.sha);}},
      el("td",{}, c.short), el("td",{}, c.subject, ...c.refs.map(r=>el("span",{class:"tag",style:"margin-left:6px"}, r))),
      el("td",{}, c.author), el("td",{}, relEl(c.ts))));
  }
  state.seenCommits = seenSet;
  box.replaceChildren(info, ...(warn?[warn]:[]), rowsTable(["commit","message","author","age"], tr, "Commits"));
}
async function openCommit(project, sha){
  let c; try{ c = await api(`/api/projects/${project}/commits/${sha}`); }catch(e){ toast(e.message,true); return; }
  $("#dBody").replaceChildren(el("div",{class:"tags"}, el("span",{class:"tag"}, c.author), el("span",{class:"tag"}, fmtTime(c.ts)), ...c.refs.map(r=>el("span",{class:"tag"}, r))),
    el("pre",{style:"max-height:none"}, c.message), el("h2",{style:"margin-top:18px"},"Changed files"), el("pre",{style:"max-height:none"}, c.stat));
  state.drawer = null; openSheet(`${c.short} · ${c.message.split("\n")[0]}`);
}

// ---- Overhead panel (Runs tab, last 7 days) from /api/projects/<n>/overhead; hidden when there is no data.
// Fetched only while the Runs tab is open, and at most once a minute per project (the page re-renders every 4 s).
const OH = {name:null, at:0};
async function loadOverhead(name){
  const box = $("#overheadPanel");
  if (OH.name===name && Date.now()-OH.at < 60000) return;
  if (OH.name!==name) box.hidden = true;  // don't show the previous project's numbers meanwhile
  OH.name = name; OH.at = Date.now();
  let d; try{ d = await api(`/api/projects/${name}/overhead`); }catch(e){ box.hidden = true; return; }
  const s = d.summary;
  if (name!==state.selected) return;
  if (!s){ box.hidden = true; return; }
  const o = d.report.overlap;
  fill(box, el("h2",{},"Multi-agent overhead, last 7 days"),
    s.reread_share==null ? null : el("div",{class:"ohmeter"}, el("span",{class:"muted small"},"Re-read share"), miniMeter(s.reread_share, "re-read share of input tokens")),
    el("div",{class:"tags"},
      el("span",{class:"tag"}, `${s.tickets} tickets · ${s.runs} runs`),
      el("span",{class:"tag"}, `${s.tokens} tokens`),
      el("span",{class:"tag"}, money(s.cost)),
      el("span",{class:"tag"}, `split ${money(s.split_cost)} vs unsplit ${money(s.unsplit_cost)}`),
      el("span",{class:"tag"}, `re-read ${s.reread_share==null?"n/a":Math.round(s.reread_share*100)+"%"}`),
      el("span",{class:"tag"}, `${o.pairs.length} overlapping pair(s), ${o.conflicts} conflict(s)`),
      d.report.resolver ? el("span",{class:"tag"}, `resolver ${money(d.report.resolver.weekly_cost)}, ${d.report.resolver.redone_resolutions} redone`) : null),
    el("div",{class:"muted small"},"Free to compute (no AI). Re-read = cache-read share of input tokens. Details: koi cost --overhead."));
  box.hidden = false;
}

// ---- Models tab: learned scores from /api/projects/<n>/models (read only).
async function loadModels(){
  const pane = $("#tab-models"); if (!state.selected) return;
  let d; try{ d = await api(`/api/projects/${state.selected}/models`); }catch(e){ pane.replaceChildren(el("div",{class:"empty"},"Can't load model scores: "+e.message)); return; }
  if (!d.rows.length){ pane.replaceChildren(emptyState("No data yet: scores appear once agent runs have been judged.")); return; }
  const min = d.min_samples;
  const unused = d.rows.filter(r=>!r.judged).length;
  const rows = state.modelsShowUnused ? d.rows : d.rows.filter(r=>r.judged>0);
  const cb = el("input",{type:"checkbox",onchange:e=>{state.modelsShowUnused=e.target.checked; loadModels();}}); cb.checked = !!state.modelsShowUnused;
  const intro = el("div",{},
    el("p",{class:"muted small"},"A run is \"judged\" when a reviewer or tester gave a verdict on it. Only judged runs count towards a model's score."+(min?` A model needs at least ${min} judged runs before koi trusts its score.`:"")),
    el("label",{class:"small"}, cb, ` show unused (${unused} rows with no judged runs hidden by default)`));
  const pct = x=> x==null ? "-" : Math.round(x*100)+"%";
  const scores = rowsTable(["role","tool","model","complexity","risk","runs (judged/total)","success","avg cost","avg tokens"],
    rows.map(r=>el("tr",{}, el("td",{},r.role), el("td",{},r.tool), el("td",{},r.model), el("td",{},r.complexity||"-"), el("td",{},r.risk||"-"),
      el("td",{},r.judged<min ? `${r.judged} of ${min} judged runs needed (too few samples; ${r.total} total)` : `${r.judged}/${r.total}`), el("td",{},r.success_rate==null?pct(r.success_rate):miniMeter(r.success_rate, `success rate of ${r.model} for ${r.role}`)), el("td",{},r.avg_cost==null?"-":money(r.avg_cost)), el("td",{},r.avg_tokens==null?"-":r.avg_tokens))), "Model scores", "No judged runs yet. Tick \"show unused\" to see every row.");
  const picks = rowsTable(["role","complexity","risk","would pick now","effort","why"],
    d.picks.map(p=>el("tr",{}, el("td",{},p.role), el("td",{},p.complexity||"-"), el("td",{},p.risk||"-"), el("td",{},p.model), el("td",{},p.effort||"-"), el("td",{},p.reason))), "Models koi would pick now", "No picks yet.");
  pane.replaceChildren(el("h2",{},"Scores"), intro, scores, el("h2",{style:"margin-top:18px"},"Would pick now"), picks, ...effortNodes(d.effort, pct));
}
// Success, sent-back runs, cost and tokens per thinking effort level, with koi's suggestions (T-393).
function effortNodes(e, pct){
  const rows = e.rows.filter(r=>state.modelsShowUnused||r.judged);
  const out = [el("h2",{style:"margin-top:18px"},"Thinking effort"),
    el("p",{class:"muted small"},"Last 90 days. \"default\" is Claude's own level. \"Sent back\" counts runs that a later stage refused. Change a level under Settings, models.effort.")];
  if (e.suggestions.length) out.push(el("ul",{}, ...e.suggestions.map(s=>el("li",{}, `${s.reason}. Suggested: `, el("code",{},`${s.key} = ${s.value}`)))));
  out.push(rowsTable(["role","size","risk","model","effort","runs (judged/total)","success","sent back","avg cost","avg tokens"],
    rows.map(r=>el("tr",{}, el("td",{},r.role), el("td",{},r.size||"-"), el("td",{},r.risk), el("td",{},r.model), el("td",{},r.effort), el("td",{},`${r.judged}/${r.total}`),
      el("td",{},pct(r.success_rate)), el("td",{},r.sent_back), el("td",{},r.avg_cost==null?"-":money(r.avg_cost)), el("td",{},r.avg_tokens==null?"-":r.avg_tokens))), "Thinking effort", "No judged runs yet."));
  return out;
}

// ---- Maintenance tab: every routine from /api/projects/<n>/jobs (routines.overview), "Run now" posts to .../jobs/<name>/run.
const CHIP_CLASS = {ok:"ok", off:"", failing:"bad", "never ran":"warn", overdue:"warn"};
async function loadMaintenance(msg){
  const pane = $("#tab-maintenance"); if (!state.selected) return;
  let d; try{ d = await api(`/api/projects/${state.selected}/jobs`); }catch(e){ pane.replaceChildren(el("div",{class:"empty"},"Can't load routines: "+e.message)); return; }
  if (!d.jobs.length){ pane.replaceChildren(emptyState("No routines to show (or the repository is not visible from here).", true)); return; }
  const cards = d.jobs.map(j=>{
    const chip = j.chip || (j.enabled ? "ok" : "off");
    const run = j.runnable ? el("button",{class:"fit",disabled:!j.enabled||j.running,onclick:async()=>{
      if (!confirm(`Run "${j.title||j.name}" now?`)) return;
      run.disabled = true; run.textContent = "Running...";
      try{ const r = await api(`/api/projects/${state.selected}/jobs/${encodeURIComponent(j.name)}/run`, {}); loadMaintenance(r.message||"done"); }
      catch(e){ loadMaintenance("Not run: "+e.message); }
    }},"Run now") : null;
    const next = !j.enabled ? "-" : j.running ? "running now" : (j.next_run ? `${fmtTime(j.next_run)} (${relTime(j.next_run)})` : "-");
    const line = (k,v)=>el("div",{class:"mrow"}, el("span",{class:"muted small"},k), el("span",{},v));
    const why = j.reason ? el("div",{class:"small muted"}, j.reason, j.setting ? [" · setting ", el("a",{href:"#",onclick:ev=>{ ev.preventDefault(); openSettingsFor(j.setting); }}, j.setting)] : "") : null;
    return el("li",{class:"mcard"},
      el("div",{class:"mhead"}, el("strong",{title:j.name}, j.title||j.name), el("span",{class:"tag "+(CHIP_CLASS[chip]||"")}, chip), run),
      el("div",{class:"small muted"}, j.schedule||""), why,
      line("Last run", j.last_run ? relEl(j.last_run) : "never"), line("Next run", next),
      j.last_ok===false && j.last_error ? el("div",{class:"mfail small"}, "Error: "+j.last_error)
        : j.last_result ? line("Result", j.last_result) : null);
  });
  pane.replaceChildren(el("p",{class:"muted small"},"Everything koi does by itself, with no AI tokens. \"Run now\" appears only where it is safe."),
    msg ? el("p",{role:"status"},msg) : "", el("ul",{class:"mlist"}, ...cards));
}

// ---- Settings tab: schema + values from /api/settings and /api/projects/<n>/settings. Secrets are write-only.
