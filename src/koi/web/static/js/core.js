"use strict";
const COLS = [["backlog","Ideas"],["planned","Ready"],["in_progress","Building"],["review","Review"],["testing","Testing"],["approve","Your OK"],["ready_to_merge","Merging"],["split","Split"],["needs_human","Needs you"],["paused","Paused"],["done","Done"],["dropped","Dropped"]]; // fallback only: same labels as workflow.LANES (test_web_static)
const $ = s => document.querySelector(s);
// light/dark: follows the system until the toggle is used; the choice is kept in localStorage
function themeNow(){ return document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark"); }
document.addEventListener("touchstart", ()=>{}, {passive:true});  // iOS Safari shows :active only with a touch listener (press.css)
document.getElementById("themeBtn").addEventListener("click", () => {
  const next = themeNow() === "light" ? "dark" : "light";
  document.documentElement.dataset.theme = next; try { localStorage.setItem("koi.theme", next); } catch (e) {}
});
let state = {overview:null, project:null, selected:localStorage.getItem("koi.project")||null, drawer:null};

function el(tag, attrs={}, ...kids){
  const e = document.createElement(tag);
  for (const [k,v] of Object.entries(attrs)){
    if (k==="class") e.className=v; else if (k.startsWith("on")) e.addEventListener(k.slice(2),v);
    else if (v!==null && v!==undefined && v!==false) e.setAttribute(k, v===true?"":v);
  }
  for (const k of kids.flat()) if (k!==null && k!==undefined && k!==false) e.append(k instanceof Node?k:document.createTextNode(String(k)));
  return e;
}
// Replace a node's children, dropping null/undefined/false (replaceChildren would print them as "null").
function fill(node, ...kids){ node.replaceChildren(...kids.flat().filter(k=>k!==null && k!==undefined && k!==false)); return node; }
// Ticket drawer helpers: never render null/undefined/empty values.
function cleanTicketText(text){
  const lines = String(text==null?"":text).split("\n");
  if (lines[0]!=="---") return lines.join("\n");
  const end = lines.indexOf("---", 1);
  if (end<0) return lines.join("\n");
  const empty = /^\w[\w-]*:\s*(null|~|''|""|\[\])\s*$/;
  return [...lines.slice(0,end).filter(l=>!empty.test(l)), ...lines.slice(end)].join("\n");
}
function ticketSummaryItems(t){
  const has = v => v!==null && v!==undefined && v!=="" && !(Array.isArray(v) && !v.length);
  const items = [];
  for (const [label,key] of [["Status","status"],["Priority","priority"],["Kind","kind"],["Parent","parent"],["Depends on","depends_on"],["Branch","branch"],["PR","pr"]]){
    const v = t[key];
    if (has(v)) items.push([label, Array.isArray(v)?v.join(", "):String(v), key]);
  }
  return items;
}
// Only http(s) becomes a link: a ticket header could hold a javascript: value. Anything else is shown as text.
function prLink(url, label){
  const u = String(url);
  return /^https?:\/\//i.test(u) ? el("a",{href:u,target:"_blank",rel:"noopener"}, label) : el("span",{class:"tag"}, u);
}
// One ticket sheet: tickets and runs open through openSheet().
let sheetOpener = null, sheetTicket = null;  // the ticket title that opened the sheet
function splitFront(text){
  const lines = String(text==null?"":text).split("\n");
  if (lines[0]!=="---") return ["", lines.join("\n")];
  const end = lines.indexOf("---", 1);
  if (end<0) return ["", lines.join("\n")];
  return [lines.slice(0,end+1).join("\n"), lines.slice(end+1).join("\n").trim()];
}
function openSheet(title, opener){
  const d = $("#drawer");
  if (!d.classList.contains("open")){  // moving inside the sheet keeps the first opener
    sheetOpener = document.activeElement;
    if (opener) sheetOpener = opener;
    const named = sheetOpener && sheetOpener.closest && sheetOpener.closest("[data-ticket]");
    sheetTicket = named ? named.dataset.ticket : null;
  }
  $("#dTitle").textContent = title;
  d.querySelector(".bd").scrollTop = 0;
  d.classList.add("open"); $("#dClose").focus();
}
function closeDrawer(){
  $("#drawer").classList.remove("open"); state.drawer=null;
  // the page redraws every few seconds: when the title is gone, find the new one of the same ticket
  if (sheetOpener && !document.contains(sheetOpener) && sheetTicket) sheetOpener = document.querySelector(`[data-ticket="${CSS.escape(sheetTicket)}"]`);
  if (sheetOpener && document.contains(sheetOpener) && sheetOpener.focus) sheetOpener.focus();
  sheetOpener = null;
}
// The stages a ticket works through, from the project's board columns (the Summary's marks and the ticket view's steps).
const STAGES_OFF = new Set(["backlog","split","needs_human","paused","done","dropped"]);
function workStages(columns){ return (columns||[]).filter(c=>!STAGES_OFF.has(c.id)); }
function sec(title, ...kids){ return el("section",{class:"sec"}, el("h2",{},title), ...kids.filter(k=>k!=null)); }
const NEXT_STEP = {backlog:"Waiting in the backlog until it is planned.", planned:"Planned: it starts when an agent is free.", paused:"Paused: nothing happens until you resume it.",
  blocked:"Blocked: it needs your decision (see below).", done:"Done: nothing more to do.", failed:"Failed: retry it, or read the history for why."};
function nextStepText(t){ return NEXT_STEP[t.status] || `Now: ${t.status}. koi moves it on by itself.`; }
document.addEventListener("keydown", e=>{
  if (e.key!=="Tab" || !$("#drawer").classList.contains("open") || document.querySelector("dialog[open]")) return;
  const f = [...$("#drawer").querySelectorAll('button,a[href],input,select,textarea,summary,[tabindex]:not([tabindex="-1"])')].filter(x=>!x.disabled && (x.checkVisibility ? x.checkVisibility() : x.offsetParent!==null));
  if (!f.length) return;
  const first=f[0], last=f[f.length-1];
  if (e.shiftKey && (document.activeElement===first || !$("#drawer").contains(document.activeElement))){ e.preventDefault(); last.focus(); }
  else if (!e.shiftKey && document.activeElement===last){ e.preventDefault(); first.focus(); }
});
function requestOpts(body){
  return body===undefined ? {} : {method:"POST", headers:{"Content-Type":"application/json","X-Koi-Token":TOKEN}, body:JSON.stringify(body)};
}
// The token changes each time the dashboard restarts, so an open tab can hold a stale one.
// Re-read it from the page (same origin, not cached). Returns false if that fails.
async function refreshToken(){
  try{
    const r = await fetch("/", {cache:"no-store"});
    if(!r.ok) return false;
    const m = (await r.text()).match(/(?:const|let) TOKEN = "([^"]+)"/);
    if(!m) return false;
    TOKEN = m[1];
    return true;
  }catch(e){ return false; }
}
async function api(path, body){
  let r = await fetch(path, requestOpts(body));
  if(r.status===403 && body!==undefined && await refreshToken()) r = await fetch(path, requestOpts(body));
  const data = await r.json().catch(()=>({error:r.statusText}));
  if (!r.ok) throw new Error(data.error||r.statusText);
  return data;
}
function toast(msg, bad){ const t=$("#toast"); t.textContent=msg; t.style.borderColor=bad?"var(--bad)":"var(--muted)"; t.style.display="block"; clearTimeout(toast.h); toast.h=setTimeout(()=>t.style.display="none",3800); }
async function act(path, body, okMsg){
  const on = document.activeElement;
  try{ const r=await api(path, body||{}); toast(okMsg||r.message||"done"); refresh(); return r; }
  catch(e){ toast(e.message, true); }
  finally{ if (on && on.closest("#needs")) setTimeout(()=>keepNeedsFocus(on)); }
}
// One time format for the whole dashboard: the browser locale and time zone (a Spanish browser shows 24h, an English one 12h).
// fmtTime = absolute date and time; relTime = "5 min. ago" (Intl, so it follows the same locale).
const DT_ABS = new Intl.DateTimeFormat(undefined, {dateStyle:"medium", timeStyle:"short"});
const DT_REL = new Intl.RelativeTimeFormat(undefined, {numeric:"auto", style:"short"});
function parseTs(ts){ if(!ts) return null; const d=new Date(ts); return isNaN(d) ? null : d; }
function fmtTime(ts){ const d=parseTs(ts); return d ? DT_ABS.format(d) : ""; }
function relTime(ts){
  const d=parseTs(ts); if(!d) return "";
  const s=(d.getTime()-Date.now())/1000;
  for (const [unit,secs] of [["day",86400],["hour",3600],["minute",60]]) if (Math.abs(s)>=secs) return DT_REL.format(Math.trunc(s/secs), unit);
  return DT_REL.format(Math.trunc(s), "second");
}
// Server sentences carry times as tokens (UTC, minutes, no seconds; same pattern as koi/times.py), shown in the viewer's zone.
const TIME_TOKEN = /(?<!\w)\d{4}-\d\d-\d\dT\d\d:\d\d\+00:00(?!\w)/g;
const DT_WHEN = new Intl.DateTimeFormat(undefined, {weekday:"short", hour:"2-digit", minute:"2-digit"});
// A weekday alone is ambiguous more than 6 days away, so those get the date.
function fmtWhen(ts){ const d=parseTs(ts); return !d ? "" : Math.abs(d.getTime()-Date.now()) > 6*86400000 ? DT_ABS.format(d) : DT_WHEN.format(d); }
// A reset in the least room: the time within a day, else the weekday, else the date.
const DT_TIME = new Intl.DateTimeFormat(undefined, {hour:"2-digit", minute:"2-digit"});
const DT_DAY = new Intl.DateTimeFormat(undefined, {weekday:"short"}), DT_DATE = new Intl.DateTimeFormat(undefined, {day:"numeric", month:"short"});
function fmtReset(ts){
  const d=parseTs(ts); if (!d) return "";
  const ahead = Math.abs(d.getTime()-Date.now());
  return (ahead < 86400000 ? DT_TIME : ahead > 6*86400000 ? DT_DATE : DT_DAY).format(d);
}
function timeStr(text){ return String(text==null?"":text).replace(TIME_TOKEN, ts=>fmtWhen(ts)||ts); }
// Feeds show the relative time; the absolute time is on hover (title) and in the <time> datetime attribute.
function relEl(ts){ return ts ? el("time",{datetime:ts, title:fmtTime(ts)}, relTime(ts)) : ""; }
// How long something runs so far: "4 min", "1 hr 5 min" (same locale as the other times); "" when unknown.
function forTime(ts){
  const d=parseTs(ts); return d ? forSecs((Date.now()-d.getTime())/1000) : "";
}
// A number of seconds in the same words.
function forSecs(secs){
  const s=Math.max(0, Math.trunc(secs)), m=Math.trunc(s/60);
  const unit=(n,u)=>new Intl.NumberFormat(undefined, {style:"unit",unit:u,unitDisplay:"short"}).format(n);
  return m<1 ? unit(s,"second") : [m>=60 ? unit(Math.trunc(m/60),"hour") : "", m%60 ? unit(m%60,"minute") : ""].filter(Boolean).join(" ");
}
function whenEl(ts){ return ts ? el("time",{datetime:ts, title:fmtTime(ts)}, fmtWhen(ts)) : ""; }
// timeStr as nodes: strings and <time> elements (absolute time on hover). Append as text nodes only.
function timeNodes(text){
  if (text==null) return [];
  const s=String(text), out=[]; let at=0;
  for (const m of s.matchAll(TIME_TOKEN)){
    if (!parseTs(m[0])) continue;
    if (m.index>at) out.push(s.slice(at, m.index));
    out.push(whenEl(m[0])); at=m.index+m[0].length;
  }
  if (at<s.length) out.push(s.slice(at));
  return out;
}
function money(v){ return "$"+(v||0).toFixed(2); }
const SUB_COST_LABEL = "API-equivalent (included in your plan)";
// "Name <email>" -> the name shown, the email as a tooltip. Text nodes only: the name is never parsed as HTML.
function requestedBy(v){
  if (!v) return null;
  const m = /^(.*?)\s*<([^<>\s]+)>$/.exec(String(v));
  const name = m && m[1] ? m[1] : String(v), email = m ? m[2] : null;
  return el("p",{class:"muted"}, "requested by ", el("span",{id:"reqBy", title:email||null}, name));
}
// Priority 1 (most urgent) sorts first; a missing or bad value counts as 3 (normal). Ties: by ticket number.
function prioOf(t){ return Number(t.priority)||3; }
function ticketNum(id){ return parseInt(String(id).replace(/\D/g,""),10)||0; }
function byPriority(a,b){ return (prioOf(a)-prioOf(b)) || (ticketNum(a.id)-ticketNum(b.id)); }
function prioTag(t, title){ const n=prioOf(t); return el("span",{class:"tag", title:title||"priority (1 = most urgent)"}, `P${n}`, PRIORITIES[n] ? el("span",{class:"pword"}, " "+PRIORITIES[n]) : null); }
// Plain stage names for cards and the phone Stage selector (filled from the board's columns on each render).
const STAGE_NAMES = Object.fromEntries(COLS);  // until the project's own names are loaded
function stageLabel(st){ return STAGE_NAMES[st] || st; }
// A stored code such as "changes_requested" as words.
function plainCode(code){ return String(code).replaceAll("_", " "); }
// The Stage selector lists the board's columns. Rebuild its options only when the list changes, so an open picker isn't reset every refresh.
function fillStageSelect(board){
  const sel = $("#stageSel");
  const ids = [...board.querySelectorAll(".col")].map(c=>c.dataset.st);
  const key = ids.join(",");
  if (sel.dataset.ids === key) return;
  sel.dataset.ids = key;
  const picked = sel.value;
  sel.replaceChildren(...ids.map(st=>el("option",{value:st}, stageLabel(st))));
  if (ids.includes(picked)) sel.value = picked;  // another column came or went: the choice stays
}
// Jump to a stage: the board snaps to that column. Reduced-motion users get an instant jump.
$("#stageSel").addEventListener("change", e=>{
  const col = document.querySelector(`#tab-board .col[data-st="${CSS.escape(e.target.value)}"]`);
  if (col) col.scrollIntoView({behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", inline:"start", block:"nearest"});
});

function bytes(n){ const u=["B","KB","MB","GB","TB"]; let v=n||0, i=0; while(v>=1024 && i<u.length-1){ v/=1024; i++; } return (i?v.toFixed(1):String(v))+" "+u[i]; }
