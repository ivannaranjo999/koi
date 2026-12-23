// Sample data only. Every title in the mockup opens the ticket view through its key.
// st: column · role/model: who works · why: the one sentence of the ticket view · tags: [text, tone]
const T = (key, id, title, st, extra) => ({key, id, title, st, tags:[], about:"", why:"", ...extra});
const LIST = [
  T("export","HT-41","Export my habits to a spreadsheet","backlog",{tags:[["P4 low",""],["waiting to be planned",""]],why:"It is an idea that koi has not planned yet."}),
  T("sounds","HT-44","Play a small sound when a streak grows","backlog",{tags:[["auto",""],["P5 someday",""]],why:"koi suggested it. It waits to be planned."}),
  T("dark","HT-35","Add a dark mode","planned",{tags:[["P2 high",""],["medium",""]],why:"It is next in line and starts when an agent is free."}),
  T("remind","HT-36","Remind me in the evening if I forgot a habit","planned",{tags:[["P3 normal",""],["large",""],["re-planned 1×",""]],why:"It waits for the sign-in work, which must be finished first."}),
  T("sort","HT-38","Let me drag habits into my own order","planned",{tags:[["P3 normal",""],["small",""]],why:"It waits because another ticket is changing the same file."}),
  T("signin","HT-31","Sign in with an email link","in_progress",{tags:[["P1 urgent",""],["programmer · sonnet","live"],["sensitive","warn"],["$1.20",""]],why:"A programmer is building it now.",step:2,since:"14 min"}),
  T("calendar","HT-33","Show a month calendar for each habit","in_progress",{tags:[["P3 normal",""],["uiux · opus","live"],["proof","ok"],["$0.80",""]],why:"A designer is drawing the calendar now.",step:2,since:"6 min"}),
  T("streak","HT-29","Count streaks correctly across time zones","review",{tags:[["P2 high",""],["blocked","bad"],["1 conflict run · $0.30",""]],why:"A reviewer is checking it, after a merge conflict was resolved.",step:3}),
  T("empty","HT-30","Friendlier first screen when there are no habits","testing",{tags:[["P3 normal",""],["running checks · no AI","live"],["no proof",""]],why:"The automatic checks are running, without AI.",step:3}),
  T("colors","HT-27","Pick a colour for each habit","approve",{tags:[["waits for your OK","warn"],["proof","ok"],["$0.95",""]],why:"It is built and tested, and waits for your OK.",step:4}),
  T("backup","HT-26","Back up my data every night","ready_to_merge",{tags:[["waiting for its full check",""],["no AI",""]],why:"It is being merged, after one last full check.",step:4}),
  T("share","HT-22","Share my progress with a friend","split",{tags:[["P4 low",""]],sum:"Split into 3 parts: 1 done, 2 waiting",why:"It was too big, so koi split it into smaller parts."}),
  T("lang","HT-34","Show the app in Spanish","needs_human",{tags:[["waits for your answer since 09:12","warn"],["blocked","bad"]],why:"It waits for your answer to one question."}),
  T("widget","HT-25","Home screen widget for today's habits","paused",{tags:[["P4 low",""]],why:"You paused it. It stays here until you resume it."}),
  T("check","HT-24","Tick off a habit with one tap","done",{tags:[["proof","ok"],["$0.40",""]],why:"It is finished and in the app.",step:4,at:"11:40",shot:"list"}),
  T("chart","HT-23","Weekly progress chart","done",{tags:[["proof","ok"],["$0.75",""]],why:"It is finished and in the app.",step:4,at:"10:05",shot:"chart"}),
  T("speed","HT-21","Open the app faster on old phones","done",{tags:[["no proof",""],["$0.35",""]],why:"It is finished and in the app.",step:4,at:"08:30"}),
];
const TICKETS = Object.fromEntries(LIST.map(t => [t.key, t]));
const COLUMNS = [["backlog","Ideas"],["planned","Ready"],["in_progress","Building"],["review","Review"],["testing","Testing"],["approve","Your OK"],["ready_to_merge","Merging"],["split","Split"],["needs_human","Needs you"],["paused","Paused"],["done","Done"]];
const STEPS = ["Planning","Building","Checking","Finishing"];

// Needs you: one sample of each kind.
const NEEDS = [
  {kind:"Question", ticket:"lang", title:"Show the app in Spanish", text:"Should dates and numbers also follow Spanish rules, or only the words?", field:"Your answer", buttons:[["Answer","primary","Answer sent. The team continues."]]},
  {kind:"Your OK", ticket:"colors", title:"Pick a colour for each habit", text:"This is how it looks. Is it right?", shot:"colors", field:"What should change? (only for Change)", buttons:[["OK","primary","Approved. It will be added to the app."],["Change","","Your changes were sent to the team."]]},
  {kind:"Data", ticket:"chart", title:"Real habit history for testing", text:"The team would like to read the folder “~/habit-backups” to test with real data. It only reads.", buttons:[["Allow","primary","Allowed. The team can read that folder."],["Skip","","Skipped. The team uses sample data."]]},
  {kind:"Your step", ticket:"signin", title:"Create an email sending key", text:"Sign up at your email provider, then add the key to koi's secrets file. Only you can do this.", buttons:[["Done","primary","Marked as done."]]},
  {kind:"Deploy failed", ticket:"chart", title:"The new version did not go online", text:"The server did not answer after the update. The old version is still running.", buttons:[["Try again","primary","Trying the deploy again."],["Dismiss","","Dismissed."]]},
];

// Small drawn "screenshots", so proof pictures need no image files.
function shot(kind){
  const r = (x,y,w,h,f,rx=3) => `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${rx}" fill="${f}"/>`;
  let body = "";
  if (kind==="chart") body = [30,52,44,70,62,84,76].map((h,i)=>r(16+i*26,108-h,16,h,i===5?"#e8907f":"#7fb8c0")).join("");
  else if (kind==="colors") body = ["#e8907f","#f0cd8c","#8fd0b9","#a9caf2","#cdbcf2"].map((c,i)=>`<circle cx="${28+i*36}" cy="46" r="13" fill="${c}"/>`).join("") + r(16,76,168,12,"#dfe4ea") + r(16,94,120,12,"#dfe4ea");
  else body = [0,1,2].map(i=>r(16,30+i*27,168,21,"#eef1f4") + r(23,35+i*27,11,11,i<2?"#8fd0b9":"#cbd2da") + r(42,37+i*27,90-i*14,7,"#8894a3")).join("");
  return `<svg class="shot" viewBox="0 0 200 120" role="img" aria-label="Proof picture: ${kind} screen">${r(0,0,200,120,"#fffdf8",0)}${r(0,0,200,20,"#2f4566",0)}${r(16,7,54,6,"#f5e6cc")}${body}</svg>`;
}
const esc = s => String(s).replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const link = t => `<a class="title" href="#/ticket/${t.key}">${esc(t.title)}</a>`;
const tag = ([text, tone]) => `<span class="tag ${tone}">${esc(text)}</span>`;
const stepper = n => `<span class="steps" role="img" aria-label="Step ${n} of 4: ${STEPS[n-1]}">${STEPS.map((_,i)=>`<i class="${i<n?"on":""}"></i>`).join("")}</span><span class="muted">${STEPS[n-1]}</span>`;
