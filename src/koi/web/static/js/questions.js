// ---- Planner questions (T-409): rows in Needs you and in the ticket view, answered in place.
// Question text comes from agents: it only ever goes in through el() as text nodes, never innerHTML.
// What the person typed, per question: survives the 4 s refresh and is shared by Needs you and the ticket view.
const Q_DRAFTS = new Map();
const qKey = q => [q.project, q.ticket, q.id].join(" ");
const sinceNodes = (before, ts) => [before, el("time",{datetime:ts, title:fmtTime(ts)}, fmtWhen(ts))];

// One question. onAnswered(message) runs after koi stored the answer; inTicket leaves out the ticket link.
function questionRow(q, {inTicket=false, onAnswered=null}={}){
  const key = qKey(q), name = `${q.ticket} ${q.id}`;
  const send = async body => {
    const off = [...row.querySelectorAll("button,input")]; off.forEach(x=>{ x.disabled = true; });
    const r = await act(`/api/questions/${encodeURIComponent(q.ticket)}/${encodeURIComponent(q.id)}/answer`, {project:q.project, ...body});
    if (!r){ off.forEach(x=>{ x.disabled = false; }); return; }
    Q_DRAFTS.delete(key);
    if (onAnswered) onAnswered(r.message);
  };
  const def = q.default.toLowerCase();
  const useDefault = q.default ? el("button",{type:"button","aria-label":`Use default for ${name}`,onclick:()=>send({use_default:true})}, "Use default") : null;
  let controls;
  if (q.yes_no){
    controls = el("div",{class:"qans",role:"group","aria-label":q.text}, ...["Yes","No"].map(v=>{
      const isDef = v.toLowerCase()===def, label = v+(isDef?" (default)":"");
      return el("button",{type:"button",class:isDef?"primary":"","aria-label":`${label}: ${name}`,onclick:()=>send({answer:v.toLowerCase()})}, label);
    }), def==="yes" || def==="no" ? null : useDefault);  // a longer default ("no, keep it") stays reachable
  } else {
    const input = el("input",{type:"text","aria-label":q.text,maxlength:4000,placeholder:"Your answer",oninput:e=>Q_DRAFTS.set(key, e.target.value)});
    input.value = Q_DRAFTS.has(key) ? Q_DRAFTS.get(key) : q.default;
    controls = el("form",{class:"qans",onsubmit:e=>{ e.preventDefault();
      if (!input.value.trim()){ toast("Write your answer first.", true); input.focus(); return; }
      send({answer:input.value}); }},
      input, el("button",{class:"primary","aria-label":`Answer ${name}`}, "Answer"), useDefault);
  }
  const row = el("div",{class:"na question","data-q":key},
    el("div",{class:"head"},
      inTicket ? el("b",{}, q.id) : [el("a",{href:"#",title:q.title||"",onclick:e=>{ e.preventDefault(); openTicket(q.project, q.ticket); }}, q.ticket), el("span",{class:"muted small"}, `${q.project} · ${q.id}`)],
      q.waiting_since ? el("span",{class:"tag warn"}, ...sinceNodes("waits for you since ", q.waiting_since))
        : q.kind==="go" ? el("span",{class:"tag",title:"Work does not wait: koi uses the default until you answer"}, "goes on with the default") : null),
    el("p",{class:"qtext"}, q.text),
    q.yes_no && q.default && def!=="yes" && def!=="no" ? el("p",{class:"why"}, `Default: ${q.default}`) : null,
    controls);
  return row;
}

// Needs you: loads and draws the open questions. Returns how many there are, or null when unknown.
async function loadQuestions(){
  let list;
  try{ list = (await api("/api/questions")).questions || []; }
  catch(e){
    $("#questionsErr").textContent = "Can't load the planner's questions: "+e.message;
    return loadQuestions.count || null;  // rows already on the page stay, with what was typed
  }
  $("#questionsErr").textContent = "";
  renderQuestions(list);
  return loadQuestions.count = list.length;
}
function renderQuestions(list){
  const key = JSON.stringify(list);
  if (key===renderQuestions.last) return;  // nothing changed: keep the inputs and the focus
  renderQuestions.last = key;
  const live = new Set(list.map(qKey));
  for (const k of Q_DRAFTS.keys()) if (!live.has(k)) Q_DRAFTS.delete(k);
  // a redraw keeps the keyboard where it was: same question, same control (and the cursor in a text box)
  const box = $("#questionsList"), on = document.activeElement, controls = row => [...row.querySelectorAll("a,input,button")];
  const held = on && box.contains(on) ? on.closest(".question") : null;
  const at = held ? {q:held.dataset.q, i:controls(held).indexOf(on), from:on.selectionStart, to:on.selectionEnd} : null;
  box.replaceChildren(...list.map(q=>questionRow(q)));
  const row = at && [...box.children].find(r=>r.dataset.q===at.q);
  const again = row && controls(row)[at.i];
  if (again){ again.focus({preventScroll:true}); if (at.from!=null) again.setSelectionRange(at.from, at.to); }
}

// Ticket view: the same rows; an answered one turns into a line of text (the sheet is not redrawn by the refresh).
function ticketQuestions(t){
  if (!(t.questions||[]).length) return null;
  return el("div",{class:"questions"}, ...t.questions.map(q=>{
    const row = questionRow(q, {inTicket:true, onAnswered:msg=>{
      const done = el("p",{class:"muted",tabindex:-1}, msg+". koi uses it within a few seconds."); row.replaceWith(done); done.focus(); }});
    return row;
  }));
}
