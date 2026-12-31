// ---- Speed: the Speed box (#speedPanel), opened by the status button of the top bar (shell.js).
// At the top the button's words, then what koi does without agents and the usage bars; why, in sentences, stays closed.
const SPEED_WARN = new Set(["week_pace","session_pace","usage_line","unknown_usage","api_cap","paused","usage_pause","same_file_cap"]);
const SET_WHY = {"billing.pace":"which windows koi paces","billing.pace_week_slow":"how far ahead of the week's even pace koi still runs 1 agent",
  "billing.pace_week_full":"how far ahead of the week's even pace koi runs at full speed","billing.pace_resume_margin":"how far under the limit koi goes on after a pause","billing.reserve_for_me":"usage koi keeps for you",
  "billing.slow_band":"the band before the usage line where koi slows to 1","billing.max_parallel":"agents at once in this project",
  "limits.max_same_file":"in-flight tickets that may touch the same file","billing.per_day_usd":"API spending per day","billing.per_month_usd":"API spending per month"};
function speedOf(o){ return o && o.supervisor && o.supervisor.running ? o.speed : null; }
function renderSpeed(o){
  renderStatus(o);
  const dlg = $("#speedPanel"); if (dlg && dlg.open) fillSpeed(o);
}
// The window that holds koi back: the pacing one, else the first that is not ok.
function leadWindow(sp){
  const ws = sp.windows || [], name = sp.cause === "week_pace" ? "week" : sp.cause === "session_pace" ? "session" : "";
  return ws.find(w=>w.name === name) || ws.find(w=>w.state === "stop") || ws.find(w=>w.state === "slow");
}
function winRow(w, lead){
  const n = w.name === "week" ? "Week (7 days)" : w.name === "session" ? "Session (5 hours)" : w.name;
  const ahead = w.ahead == null ? "timing unknown" : `${w.ahead > 0 ? w.ahead + " points ahead" : w.ahead < 0 ? (-w.ahead) + " points behind" : "on pace"}`;
  return el("tr",{class:lead?"lead":null}, el("th",{scope:"row"}, n), el("td",{}, w.pct == null ? "?" : `${w.pct}%`), el("td",{}, w.passed == null ? "?" : `${w.passed}%`), el("td",{}, w.target == null ? "?" : `${w.target}%`),
    el("td",{}, ahead), el("td",{}, `full speed up to +${w.full}, 1 agent up to +${w.slow}, then wait`), el("td",{}, w.resets ? fmtTime(w.resets) : "unknown"));
}
// Bars and short words first; the sentences, bands and settings sit in the closed "why" (#speedWhy, static markup,
// so it stays open and keeps the focus while the panel refreshes).
function fillSpeed(o){
  const sp = speedOf(o), ws = usageWindows(o), lead = sp && leadWindow(sp);
  $("#speedText").textContent = statusWords(o);
  const busy = $("#speedBusy"), activity = sp && (o.supervisor.activity || o.supervisor.busy && "working");
  busy.hidden = !activity; busy.textContent = activity ? `busy: ${activity}` : "";
  fill($("#speedWins"), ws.length ? el("div",{class:"speedwinlist"}, ...ws.map(w=>usageBar(w))) : el("p",{class:"muted small"}, "no usage reading"));
  $("#speedLegend").hidden = !ws.length;
  const image = o.image && o.image.warning;
  $("#speedImage").hidden = !image; $("#speedImage").textContent = image ? "⚠ " + image : "";
  const why = $("#speedSaid");
  fill(why, ...[sp ? sp.text : "koi is not running. Start it with: koi up -d", sp && sp.detail, sp && sp.also ? "Also limiting: " + sp.also + "." : "",
    sp && !ws.length ? "No usage window details yet (API billing, or koi has not read /usage)." : ""]
    .filter(Boolean).map(t=>el("p",{class:"small"}, ...timeNodes(t))));
  if (ws.length){
    const heads = ["window","used","time passed","even pace","pace","bands","resets"];
    why.append(el("h3",{}, "Usage windows"), el("div",{class:"rowswrap"}, el("table",{class:"rows speedwins","aria-label":"Usage windows"},
      el("thead",{}, el("tr",{}, ...heads.map(h=>el("th",{scope:"col"}, h)))),
      el("tbody",{}, ...ws.map(w=>winRow(w, lead && w.name === lead.name))))));
    for (const tr of why.querySelectorAll("tbody tr")) [...tr.children].forEach((td,i)=>td.setAttribute("data-label", heads[i]));
  }
  fillSpeedSettings(sp && sp.settings || []);
}
// The settings behind the speed, each as the command that changes it. Redrawn only when they change: the panel refreshes every 4 s.
function setCommand(key){ return `koi set config ${key} VALUE${key.includes(".") && state.selected ? ` --project ${state.selected}` : ""}`; }
function fillSpeedSettings(keys){
  const box = $("#speedSet"), cmds = keys.map(setCommand), shown = JSON.stringify(cmds);
  if (box.dataset.shown===shown) return;
  box.dataset.shown = shown; $("#speedSay").textContent = "";
  fill(box, keys.length ? [el("h3",{}, "Settings that change this"),
    el("p",{class:"muted small"}, "Run the command in a terminal with your value in place of VALUE. A running koi applies a project's setting to new runs without a restart; a machine-wide setting needs koi down, then koi up."),
    el("ul",{class:"speedsets"}, ...keys.map((k,i)=>el("li",{},
      SET_WHY[k] ? el("div",{}, SET_WHY[k]) : null,
      el("div",{class:"cmdline"}, el("code",{}, cmds[i]),
        el("button",{type:"button",class:"ghost small","aria-label":`Copy: ${cmds[i]}`,onclick:()=>copyText(cmds[i], msg=>{ $("#speedSay").textContent = msg; })}, "Copy")))))] : []);
}
function openSpeed(){
  const dlg = $("#speedPanel"); $("#speedSay").textContent = ""; $("#speedWhy").open = false; fillSpeed(state.overview);
  $("#speedClose").onclick = ()=>dlg.close();
  dlg.onclick = ev=>{ if (ev.target === dlg) dlg.close(); };  // only the backdrop is the dialog itself (padding sits on .speedbody)
  if (!dlg.open) dlg.showModal();
}
