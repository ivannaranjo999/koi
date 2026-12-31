// A small DOM for tests that run the whole dashboard script in node (test_dashboard_parity.py).
// `PAGE` (the tree of index.html) is defined before this file. An element the page does not have is
// answered with a loose stand-in, so the script still loads; only attached elements count as controls.
class Node {
  constructor(){ this.parentNode = null; this.childNodes = []; }
  get parentElement(){ return this.parentNode; }
  get children(){ return this.childNodes.filter(c=>c instanceof Element); }
  get childElementCount(){ return this.children.length; }
  get firstChild(){ return this.childNodes[0] || null; }
  get lastChild(){ return this.childNodes[this.childNodes.length-1] || null; }
  sibling(by){ const s = this.parentNode ? this.parentNode.children : []; return s[s.indexOf(this)+by] || null; }
  get nextElementSibling(){ return this.sibling(1); }
  get previousElementSibling(){ return this.sibling(-1); }
  get nextSibling(){ const s = this.parentNode ? this.parentNode.childNodes : []; return s[s.indexOf(this)+1] || null; }
  get isConnected(){ for (let n=this; n; n=n.parentNode) if (n===document.documentElement) return true; return false; }
  remove(){ if (this.parentNode){ const s = this.parentNode.childNodes; s.splice(s.indexOf(this), 1); this.parentNode = null; } }
  put(at, kids){
    const nodes = kids.map(k=>k instanceof Node ? k : new Text(k));
    for (const n of nodes) n.remove();
    const i = at ? this.childNodes.indexOf(at) : this.childNodes.length;
    this.childNodes.splice(i, 0, ...nodes);
    for (const n of nodes) n.parentNode = this;
  }
  append(...kids){ this.put(null, kids); }
  insertBefore(node, at){ this.put(at, [node]); return node; }
  replaceChildren(...kids){ for (const c of [...this.childNodes]) c.remove(); this.append(...kids); }
  before(...kids){ this.parentNode.put(this, kids); }
  replaceWith(...kids){ if (this.parentNode){ this.parentNode.put(this, kids); this.remove(); } }
  contains(n){ for (; n; n=n.parentNode) if (n===this) return true; return false; }
  get textContent(){ return this.childNodes.map(c=>c.textContent).join(""); }
  set textContent(v){ this.replaceChildren(...(v==="" || v==null ? [] : [String(v)])); }
}
class Text extends Node {
  constructor(t){ super(); this.data = String(t); }
  get textContent(){ return this.data; }
}
class Element extends Node {
  getContext(){ return null; }  // no canvas here: the pond draws nothing
  constructor(tag){
    super(); this.tag = tag; this.attrs = {}; this.on = {}; this.dataset = {}; this._value = null;
    const props = [];
    this.style = Object.assign(props, {setProperty:(k)=>props.push(k), removeProperty:()=>{}});
    this.classList = {
      list:()=>this.className.split(" ").filter(Boolean),
      contains:c=>this.classList.list().includes(c),
      add:(...c)=>{ this.className = [...new Set([...this.classList.list(), ...c])].join(" "); },
      remove:(...c)=>{ this.className = this.classList.list().filter(x=>!c.includes(x)).join(" "); },
      toggle:(c, on=!this.classList.contains(c))=>{ on ? this.classList.add(c) : this.classList.remove(c); return on; },
    };
  }
  setAttribute(k, v){
    this.attrs[k] = String(v);
    if (k.startsWith("data-")) this.dataset[k.slice(5).replace(/-(\w)/g, (_, c)=>c.toUpperCase())] = String(v);
    if (["hidden","disabled","checked","open"].includes(k)) this["_"+k] = true;
  }
  getAttribute(k){ return k in this.attrs ? this.attrs[k] : null; }
  removeAttribute(k){ delete this.attrs[k]; this["_"+k] = false; }
  addEventListener(type, fn){ (this.on[type] ||= []).push(fn); }
  get tagName(){ return this.tag.toUpperCase(); }
  get value(){
    if (this._value!==null) return this._value;
    if (this.tag==="select") return this.children[0]?.getAttribute("value") || "";
    return this.attrs.value || "";
  }
  set value(v){ this._value = String(v); }
  focus(){ document.activeElement = this; }
  click(){ fire(this, "click"); }
  requestSubmit(){ fire(this, "submit"); }
  showModal(){ this.open = true; }
  close(){ this.open = false; fire(this, "close"); }
  scrollIntoView(){ this.scrolled = true; }
  setSelectionRange(){}
  getClientRects(){ return [1]; }
  getBoundingClientRect(){ return {top:0, bottom:0, left:0, width:0}; }
  checkVisibility(){ return true; }
  matches(sel){ return sel.split(",").some(s=>matchPath(this, s.trim().split(/\s+/))); }
  closest(sel){ for (let n=this; n; n=n.parentNode) if (n.matches(sel)) return n; return null; }
  all(){ return this.children.flatMap(c=>[c, ...c.all()]); }
  querySelectorAll(sel){ return this.all().filter(e=>e.matches(sel)); }
  querySelector(sel){ return this.querySelectorAll(sel)[0] || null; }
}
for (const [prop, attr] of [["id","id"],["className","class"],["title","title"],["type","type"],["href","href"],["src","src"],["alt","alt"]])
  Object.defineProperty(Element.prototype, prop, {get(){ return this.attrs[attr] || ""; }, set(v){ this.setAttribute(attr, v); }});
for (const flag of ["hidden","disabled","checked","open"])
  Object.defineProperty(Element.prototype, flag, {get(){ return !!this["_"+flag]; }, set(v){ this["_"+flag] = !!v; }});

// One simple selector: tag, #id, .class, [attr] and [attr="value"], in any mix.
function matchOne(e, s){
  const parts = s.match(/^[\w-]+|#[\w-]+|\.[\w-]+|\[[^\]]+\]|:not\([^)]*\)/g) || [];
  return parts.every(p=>{
    if (p[0]==="#") return e.id===p.slice(1);
    if (p[0]===".") return e.classList.contains(p.slice(1));
    if (p[0]===":") return !matchOne(e, p.slice(5,-1));
    if (p[0]!=="[") return e.tag===p;
    const [k, v] = p.slice(1,-1).split("=");
    return v===undefined ? k in e.attrs : e.getAttribute(k)===v.replace(/^"|"$/g,"");
  });
}
function matchPath(e, path){
  if (!matchOne(e, path[path.length-1])) return false;
  let at = e.parentNode;
  for (let i=path.length-2; i>=0; i--){
    while (at && !matchOne(at, path[i])) at = at.parentNode;
    if (!at) return false;
    at = at.parentNode;
  }
  return true;
}
// Run the listeners of an element, then those of its parents and of the document.
function fire(target, type, more={}){
  let stopped = false;
  const e = {type, target, cancelable:true, preventDefault(){}, stopPropagation(){ stopped = true; }, ...more};
  const chain = []; for (let n=target; n; n=n.parentNode) chain.push(n);
  chain.push(document);
  for (const n of chain){
    for (const fn of [...(n.on[type] || []), ...(n["on"+type] ? [n["on"+type]] : [])]){ e.currentTarget = n; fn(e); }
    if (stopped || type==="toggle" || type==="close") break;
  }
}
function build(spec){
  if (typeof spec==="string") return new Text(spec);
  const e = new Element(spec.tag);
  for (const [k, v] of Object.entries(spec.attrs)) e.setAttribute(k, v ?? "");
  e.append(...spec.kids.map(build));
  return e;
}
const document = {fonts:{ready:Promise.resolve()}, 
  on:{}, activeElement:null, focused:true,
  hasFocus(){ return this.focused; },
  documentElement:build(PAGE),
  addEventListener(type, fn){ (this.on[type] ||= []).push(fn); },
  createElement:tag=>new Element(tag),
  createTextNode:t=>new Text(t),
  contains(n){ return this.documentElement.contains(n); },
  querySelector(sel){
    const found = this.documentElement.matches(sel) ? this.documentElement : this.documentElement.querySelector(sel);
    if (found || !sel.startsWith("#") || sel.includes(" ")) return found;
    if (!this.missing[sel]){  // a detached parent, so code that moves elements around still runs
      this.missing[sel] = Object.assign(new Element("div"), {id:sel.slice(1)});
      new Element("div").append(this.missing[sel]);
    }
    return this.missing[sel];
  },
  missing:{},
  getElementById(id){ return this.querySelector("#"+id); },
  querySelectorAll(sel){ return this.documentElement.querySelectorAll(sel); },
};
document.body = document.documentElement.querySelector("body");
const store = {};
const localStorage = {getItem:k=>k in store ? store[k] : null, setItem:(k,v)=>{ store[k] = String(v); }, removeItem:k=>{ delete store[k]; }};
const session = {};
const sessionStorage = {getItem:k=>k in session ? session[k] : null, setItem:(k,v)=>{ session[k] = String(v); }, removeItem:k=>{ delete session[k]; }};
let reloads = 0;
const location = {reload(){ reloads++; }, hash:"", hostname:"localhost", protocol:"http:", host:"localhost"};
const history = {replaceState(_s, _t, h){ location.hash = h; }};
const window = {on:{}, addEventListener(type, fn){ (this.on[type] ||= []).push(fn); }, scrollTo(){}};
const navigator = {};
const CSS = {escape:s=>s};
const innerWidth = 1280;
const matchMedia = ()=>({matches:false, addEventListener(){}});
class Watcher { observe(){} unobserve(){} disconnect(){} }
const MutationObserver = Watcher, IntersectionObserver = Watcher, ResizeObserver = Watcher;
const requestAnimationFrame = ()=>1, cancelAnimationFrame = ()=>{};
const KoiQR = {encode:()=>({size:1, modules:[[true]]})};
let ask = ()=>true;  // a test may answer no
const confirm = text=>ask(text);
const getComputedStyle = ()=>({scrollSnapType:"none"});
const fetch = ()=>new Promise(()=>{});  // nothing leaves the test
const realTimeout = setTimeout;
setTimeout = setInterval = ()=>0;  // no timers of the page: the test drives it
clearTimeout = clearInterval = ()=>{};
