// ---- Held tickets (T-499): tickets handed to the person, with the reason, answered in place in Needs you.
// Reasons and questions come from agents: they only go in through el() as text nodes.
// What the person typed per ticket survives the 4 s refresh.
const HOLD_DRAFTS = new Map();
const holdKey = h => [h.project, h.ticket].join(" ");

function holdRow(h){
  const key = holdKey(h), base = `/api/projects/${encodeURIComponent(h.project)}/tickets/${encodeURIComponent(h.ticket)}`;
  const send = async (verb, body) => {
    const off = [...row.querySelectorAll("button,textarea")]; off.forEach(x=>{ x.disabled = true; });
    if (await act(`${base}/${verb}`, body)) HOLD_DRAFTS.delete(key);
    else off.forEach(x=>{ x.disabled = false; });
  };
  let controls;
  if (h.finish){
    controls = el("div",{class:"howrow"}, el("button",{type:"button",class:"primary","aria-label":`Mark ${h.ticket} done`,onclick:()=>send("done", {})}, "Mark done"));
  } else {
    const input = el("textarea",{rows:2,maxlength:4000,"aria-label":h.answer?`Your answer for ${h.ticket}`:`Note for the agents on ${h.ticket}`,
      placeholder:h.answer?"Your answer to the agents":"Note for the agents (optional)", oninput:e=>HOLD_DRAFTS.set(key, e.target.value)});
    input.value = HOLD_DRAFTS.get(key) || "";
    const go = e => {
      e.preventDefault();
      if (h.answer && !input.value.trim()){ toast("Write your answer first.", true); input.focus(); return; }
      send("retry", {note:input.value.trim()});
    };
    input.addEventListener("keydown", e=>{ if (e.key==="Enter" && (e.ctrlKey||e.metaKey)) go(e); });
    controls = el("form",{class:"gateform",onsubmit:go}, input,
      el("button",{class:"primary","aria-label":`${h.answer?"Answer":"Retry"} ${h.ticket}`}, h.answer ? "Answer" : "Retry"));
  }
  const row = el("div",{class:"na hold","data-row":key},
    el("div",{class:"head"},
      el("a",{href:"#",onclick:e=>{ e.preventDefault(); openTicket(h.project, h.ticket); }}, h.ticket),
      el("span",{class:"muted small"}, h.project),
      el("span",{class:"what"}, h.title),
      el("span",{class:"tag warn"}, ...(h.since ? sinceNodes("waits for you since ", h.since) : ["waits for you"]))),
    h.questions.length ? el("ul",{class:"checklist","aria-label":"Questions"}, ...h.questions.map(q=>el("li",{}, q))) : el("p",{class:"why"}, ...timeNodes(h.reason)),
    h.command ? [el("p",{class:"muted small"}, "A retry alone stops at the same point. Run this in a terminal, or change the setting and press Retry:"),
      el("pre",{class:"how",tabindex:0,"aria-label":`Command for ${h.ticket}`}, h.command),
      el("div",{class:"howrow"}, el("button",{type:"button",class:"ghost small",onclick:()=>copyText(h.command)}, "Copy"))] : null,
    controls);
  return row;
}
