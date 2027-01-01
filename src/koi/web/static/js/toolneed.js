// ---- Project tools: the PROJECT-TOOLS row in Needs you. Yes lets koi build the steps on the card, Dismiss hides them.
// Steps, notes and the build log are untrusted text: they only go in through el() as text nodes.
// The id stands for exactly these steps: when they changed meanwhile, koi refuses and the card is drawn again.
function toolNeedRow(a){
  const buttons = [];
  const send = async (verb, msg) => {
    for (const b of buttons) b.disabled = true;
    const ok = await act(`/api/actions/${encodeURIComponent(a.ticket)}/${encodeURIComponent(a.id)}/${verb}`, {project:a.project}, msg);
    if (!ok) for (const b of buttons) b.disabled = false;
  };
  const text = (label, body, cls="how") => [el("p",{class:"why"}, label), el("pre",{class:cls, tabindex:0, "aria-label":label}, body)];
  const yes = a.state==="failed" ? "Try again" : "Yes, build";
  if (a.can_build) buttons.push(el("button",{type:"button",class:"primary","aria-label":`${yes}: project tools of ${a.project}`,
    onclick:()=>send("apply", "koi builds the image now")}, yes));
  buttons.push(el("button",{type:"button",class:"ghost","aria-label":`Dismiss the project tools of ${a.project}`,
    title:"koi asks again only when the steps change",onclick:()=>send("resolve", "Dismissed")}, "Dismiss"));
  return el("div",{class:"na step"}, kindLine("Project tools", a.project), el("p",{class:"ntitle"}, a.what),
    el("p",{class:"why"}, a.why), blocksLine(a), ...text("The steps", a.steps, "how steps"),
    ...(a.output ? text("The end of the build log", a.output) : []),
    ...(a.can_build ? [] : text("What to do", a.how)),
    el("div",{class:"howrow"}, ...buttons));
}
