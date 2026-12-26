// ---- Stop or restart one running agent (T-525). For every view that shows a run: {id, role, ticket}.
function runButtons(project, run){
  const base = `/api/projects/${encodeURIComponent(project)}`, who = `the ${run.role} on ${run.ticket}`;
  const buttons = [];
  const button = (label, question, path, body)=>{
    const b = el("button",{type:"button",class:"ghost","aria-label":`${label} ${who}`,onclick:async ()=>{
      if (!confirm(question)) return;
      for (const x of buttons) x.disabled = true;  // until koi answered: a double click asks once
      await act(base+path, body);
      for (const x of buttons) x.disabled = false;
    }}, label);
    buttons.push(b);
  };
  button("Stop", `Stop ${who}? This pauses ${run.ticket}. The work so far is kept, and Resume goes on with it.`,
    `/tickets/${encodeURIComponent(run.ticket)}/pause`, {run:run.id});
  button("Restart", `Restart ${who}? koi stops it and starts the same stage again. The work so far is kept.`,
    `/runs/${run.id}/restart`);
  return buttons;
}
