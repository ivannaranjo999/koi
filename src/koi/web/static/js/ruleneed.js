// ---- Proposed house rules (T-472): RULES rows in Needs you. Accept adds the rule, Dismiss never asks again.
// Names, texts and reasons come from agents: they only go in through el() as text nodes.
function ruleNeedRow(a){
  const send = async (verb, msg) => {
    accept.disabled = dismiss.disabled = true;
    const ok = await act(`/api/actions/${encodeURIComponent(a.ticket)}/${encodeURIComponent(a.id)}/${verb}`, {project:a.project}, msg);
    if (!ok) accept.disabled = dismiss.disabled = false;
  };
  const accept = el("button",{type:"button",class:"primary","aria-label":`Accept the house rule ${a.id} for ${a.project}`,
    title:"Every agent follows it from its next run",onclick:()=>send("apply", `${a.id} is a house rule now`)}, "Accept");
  const dismiss = el("button",{type:"button",class:"ghost","aria-label":`Dismiss the house rule ${a.id} for ${a.project}`,
    title:"koi will not ask for this again",onclick:()=>send("resolve", `${a.id} dismissed; koi will not ask again`)}, "Dismiss");
  return el("div",{class:"na rule"},
    el("div",{class:"head"}, el("span",{class:"tag"}, "NEW RULE?"), el("span",{class:"muted small"}, a.project),
      el("span",{class:"what"}, el("code",{}, a.id), " · "+a.text), dismiss, accept),
    el("p",{class:"why"}, a.why), blocksLine(a));
}
