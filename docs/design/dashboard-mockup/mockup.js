// Home, the empty Home, the ticket view, routing and the clickable controls.
const $ = s => document.querySelector(s);
const state = {paused:false, stopped:false, needs:[...NEEDS]};
let sayTimer;
const say = text => { $("#live").textContent = text; clearTimeout(sayTimer); sayTimer = setTimeout(() => { $("#live").textContent = ""; }, 4000); };

function ideaForm(label, button, hint){
  return `<form class="idea" data-form="idea"><label for="idea">${label}</label>
    <div class="idealine"><input id="idea" placeholder="For example: add a dark mode" required>
    ${hint?"":'<select aria-label="Priority (optional)"><option value="">Priority (optional)</option><option>Urgent</option><option>High</option><option>Normal</option><option>Low</option><option>Someday</option></select>'}
    <button class="primary">${button}</button></div></form>`;
}
function needCard(n, i, bare){
  return `<article class="need" data-i="${i}"><p class="kind">${n.kind}</p>${bare?"":`<h3>${link({key:n.ticket,title:n.title})}</h3>`}<p>${n.text}</p>
    ${n.shot&&!bare?shot(n.shot):""}${n.field?`<textarea rows="2" aria-label="${n.field}" placeholder="${n.field}"></textarea>`:""}
    <div class="actions">${n.buttons.map(([name,cls],b)=>`<button type="button" class="${cls}" data-act="need" data-b="${b}">${name}</button>`).join("")}</div></article>`;
}
function home(){
  const now = ["signin","calendar","streak"].map(k=>TICKETS[k]), next = ["dark","remind","sort"].map(k=>TICKETS[k]);
  return `<h1 class="sr" tabindex="-1">Home</h1>
    <section class="panel">${ideaForm("What should the team do next?","Send idea")}</section>
    ${state.needs.length?`<section aria-labelledby="needsH"><h2 id="needsH">Needs you <span class="count">${state.needs.length}</span></h2><div class="grid">${state.needs.map((n,i)=>needCard(n,i)).join("")}</div></section>`:""}
    <div class="grid wide">
      <section class="panel"><h2>Now</h2><ul class="rows">${now.map(t=>`<li>${link(t)}<div class="meta">${stepper(t.step)}</div></li>`).join("")}</ul></section>
      <section class="panel"><h2>Next</h2><ol class="rows">${next.map(t=>`<li>${link(t)}</li>`).join("")}</ol><a class="more" href="#/board/queue">See the whole queue</a></section>
      <section class="panel"><h2>Done today</h2><ul class="rows">${["check","chart","speed"].map(k=>TICKETS[k]).map(t=>`<li class="done">${t.shot?shot(t.shot):""}<div>${link(t)}<div class="meta muted">${t.at}</div></div></li>`).join("")}</ul></section>
    </div>`;
}
function empty(){
  return `<div class="start"><svg class="logo big" viewBox="0 0 64 64" aria-hidden="true">${document.querySelector(".brand svg").innerHTML}</svg>
    <h1 tabindex="-1">What do you want to build?</h1>
    ${ideaForm("Describe it in your own words. One line is enough.","Start building",true)}
    <p class="muted">kAI opens and helps you set it up. Without kAI your idea is still saved as the first task.</p>
    <p class="muted">Already have code? Run <code>koi init</code> in its folder, or <code>koi project add PATH</code>.</p></div>`;
}
function ticket(key){
  const t = TICKETS[key] || TICKETS.signin;
  const stage = COLUMNS.find(c=>c[0]===t.st)[1];
  const ask = state.needs.findIndex(n=>n.ticket===t.key);
  return `<a class="back" href="#/home">← Home</a><h1 tabindex="-1">${esc(t.title)}</h1>
    <p class="why">${t.why}</p><div class="meta">${t.step?stepper(t.step):`<span class="tag">${stage}</span>`}</div>
    <div class="grid wide">
      <section class="panel"><h2>What it is</h2><p>${t.about || `As a person using the habit tracker, I want this: “${esc(t.title.toLowerCase())}”. It should work on a phone and a computer, and keep the habits I already have.`}</p><p class="muted">Asked for by you.</p></section>
      <section class="panel"><h2>Proof</h2>${t.shot||t.st==="approve"||key==="calendar"?`<div class="shots">${shot(t.shot||(key==="calendar"?"list":"colors"))}${shot("list")}</div><p class="muted">Checks: 214 passed, 0 failed.</p>`:'<p class="muted">No proof yet. Pictures and check results appear here.</p>'}</section>
      <section class="panel"><h2>Actions</h2>
        ${ask>=0?needCard(state.needs[ask], ask, true):""}
        <textarea rows="2" aria-label="Note for the team" placeholder="Optional note for the team"></textarea>
        <div class="actions"><button type="button" data-act="say" data-text="Trying again.">Retry</button>
          <button type="button" data-act="say" data-text="${t.st==="paused"?"Resumed.":"Paused."}">${t.st==="paused"?"Resume":"Pause"}</button>
          <button type="button" data-act="say" data-text="Marked done.">Mark done</button><button type="button" data-act="say" data-text="Marked as a bug.">Mark as bug</button></div>
        <div class="actions"><select aria-label="Priority"><option>Urgent</option><option>High</option><option selected>Normal</option><option>Low</option><option>Someday</option></select><button type="button" data-act="say" data-text="Priority set.">Set priority</button></div></section>
    </div>
    <details class="panel details"><summary>Details</summary>
      <h3>Logs</h3><pre tabindex="0">14:02 programmer started\n14:05 reading the sign-in page\n14:11 writing tests\n14:16 12 tests passed</pre>
      <h3>Runs</h3><div class="scroll" tabindex="0" role="region" aria-label="Runs"><table><thead><tr><th>Who</th><th>Model</th><th>Result</th><th>Cost</th><th></th></tr></thead><tbody>
        <tr><td>planner</td><td>opus</td><td>success</td><td>$0.30</td><td><button type="button">Transcript</button></td></tr>
        <tr><td>programmer</td><td>sonnet</td><td>running</td><td>$0.90</td><td><button type="button">Watch live</button></td></tr></tbody></table></div>
      <h3>Handoffs</h3><p>planner: split the work into a sign-in form and the email link. Decision: links expire after 15 minutes.</p>
      <h3>Cost and code</h3><p>$1.20 so far (API list price). Ticket ${t.id}, branch koi/${t.id}, no pull request yet. Shares one file with HT-38.</p></details>`;
}

function headline(){
  const n = state.needs.length;
  const base = state.stopped ? "Everything is stopped." : state.paused ? "Paused by you. Nothing new starts." : "2 agents are working.";
  $("#status").textContent = base + (n ? ` ${n} thing${n===1?"":"s"} need${n===1?"s":""} you.` : "");
  $("#status").classList.toggle("warn", state.paused || state.stopped);
  $("#pause").textContent = state.paused || state.stopped ? "Resume" : "Pause";
}
function render(focus){
  const [, page="home", arg] = location.hash.split("/");
  $("#main").innerHTML = page==="empty" ? empty() : page==="board" ? boardView(arg) : page==="ticket" ? ticket(arg) : home();
  if (page==="empty") $("#project").value = "empty";
  else if ($("#project").value==="empty") $("#project").value = "home";
  if (page==="board") $("#boardBtn").setAttribute("aria-current","page"); else $("#boardBtn").removeAttribute("aria-current");
  headline();
  if (focus) { window.scrollTo(0,0); $("#main h1").focus({preventScroll:true}); }
}
function openKai(setup){
  $("#kai").hidden = false; document.body.classList.add("kai-open"); $("#kaiBtn").setAttribute("aria-expanded","true");
  $("#chat").innerHTML = setup
    ? '<p class="bot">Hi, I am kAI. Let us set up your project. Who is it for, and should it run on a phone, a computer, or both?</p>'
    : '<p class="me">Why is the Spanish version not moving?</p><p class="bot">It waits for your answer about dates and numbers. You can answer it under “Needs you”.</p><p class="bot">I can also change the priority. Run this command?<code>koi priority HT-34 high</code></p><p class="actions"><button type="button" class="primary">Run it</button><button type="button">No</button></p>';
  $("#kai input").focus({preventScroll:true});
}
function closeKai(){ $("#kai").hidden = true; document.body.classList.remove("kai-open"); $("#kaiBtn").setAttribute("aria-expanded","false"); $("#kaiBtn").focus(); }

document.addEventListener("click", e => {
  const b = e.target.closest("[data-act]"); if (!b) return;
  const act = b.dataset.act;
  if (act==="need"){
    const box = b.closest(".need"), msg = state.needs[box.dataset.i].buttons[b.dataset.b][2];
    state.needs.splice(Number(box.dataset.i), 1); render(); say(msg); $("#main h1").focus({preventScroll:true});
  } else if (act==="done"){ view.doneOpen = !view.doneOpen; render(); $('[data-act="done"]').focus(); }
  else if (act==="say") say(b.dataset.text);
  else if (act==="pauseproj" || act==="stopruns") say(act==="pauseproj" ? "Project paused." : "Running agents stopped.");
  else if (act==="revoke") b.closest("li").remove();
  else if (act==="revokeall") $(".devices").innerHTML = '<li class="muted">No paired devices.</li>';
});
document.addEventListener("change", e => {
  const id = e.target.id;
  if (id==="hideAuto" || id==="showDone"){ view[id] = e.target.checked; render(); $("#"+id).focus(); }
  else if (id==="stage") $("#col-"+e.target.value).scrollIntoView({behavior:"smooth", inline:"start", block:"nearest"});
  else if (id==="lan") $("#pairing").hidden = !e.target.checked;
  else if (id==="project") location.hash = e.target.value==="empty" ? "#/empty" : "#/home";
});
document.addEventListener("submit", e => {
  if (e.target.dataset.form==="idea"){
    e.preventDefault(); e.target.reset(); say("Idea sent. The team will plan it.");
    if (location.hash==="#/empty") openKai(true);
  } else if (e.target.id==="kaiForm"){ e.preventDefault(); e.target.reset(); }
});
$("#pause").onclick = () => { state.paused = !(state.paused || state.stopped); state.stopped = false; headline(); say(state.paused?"Paused.":"Resumed."); };
$("#stop").onclick = () => { state.stopped = true; headline(); say("All agents stopped."); };
$("#phone").onclick = () => $("#phoneDlg").showModal();
$("#status").onclick = () => $("#speed").showModal();
$("#kaiBtn").onclick = () => $("#kai").hidden ? openKai(location.hash==="#/empty") : closeKai();
$("#kaiClose").onclick = closeKai;
$("#kai").onkeydown = e => { if (e.key==="Escape") closeKai(); };
$("#skip").onclick = () => $("#main").focus();
$("#theme").onclick = () => {
  const d = document.documentElement.dataset;
  const now = d.theme || (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark");
  d.theme = now==="light" ? "dark" : "light";
};
// A drawn stand-in for the pairing QR code (not scannable).
$("#qr").innerHTML = Array.from({length:441}, (_,i) => {
  const x = i%21, y = Math.floor(i/21);
  const eye = [[0,0],[14,0],[0,14]].find(([a,b]) => x>=a && x<a+7 && y>=b && y<b+7);
  const on = eye ? Math.max(Math.abs(x-eye[0]-3), Math.abs(y-eye[1]-3))!==2 : (x*7+y*11+x*y)%3===0;
  return on ? `<rect x="${x}" y="${y}" width="1" height="1"/>` : "";
}).join("");
window.addEventListener("hashchange", () => render(true));
render();
