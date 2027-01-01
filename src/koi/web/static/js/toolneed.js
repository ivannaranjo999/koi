// ---- Project tools: the PROJECT-TOOLS rows in Needs you (declared tools, and tools agents ask for). Yes lets koi build
// the steps on the card, Dismiss hides them or refuses the tool. koi words the button (`a.yes`) and every answer.
// Steps, notes and the build log are untrusted text: they only go in through el() as text nodes.
// The id stands for exactly these steps: when they changed meanwhile, koi refuses and the card is drawn again.
function toolNeedRow(a){
  const buttons = [];
  const send = async verb => {
    for (const b of buttons) b.disabled = true;
    const ok = await act(`/api/actions/${encodeURIComponent(a.ticket)}/${encodeURIComponent(a.id)}/${verb}`, {project:a.project});
    if (!ok) for (const b of buttons) b.disabled = false;
  };
  const text = (label, body, cls="how") => [el("p",{class:"why"}, label), el("pre",{class:cls, tabindex:0, "aria-label":label}, body)];
  const asked = a.state.startsWith("request"), no = asked ? "Refuse" : "Dismiss", names = `${a.tool_names.join(", ")} (${a.project})`;
  if (a.yes) buttons.push(el("button",{type:"button",class:"primary","aria-label":`${a.yes}: ${names}`,
    onclick:()=>send("apply")}, a.yes));
  buttons.push(el("button",{type:"button",class:"ghost","aria-label":`${no}: ${names}`,
    title:asked ? "koi does not ask for it again; tickets that waited go on without it" : "koi asks again only when the steps change",
    onclick:()=>send("resolve")}, no));
  return el("div",{class:"na step"}, kindLine("Project tools", a.project), el("p",{class:"ntitle"}, a.what),
    el("p",{class:"why"}, a.why), blocksLine(a), ...text("The steps", a.steps, "how steps"),
    ...(a.output ? text("The end of the build log", a.output) : []),
    ...(a.yes ? [] : text("What to do", a.how)),
    el("div",{class:"howrow"}, ...buttons));
}
