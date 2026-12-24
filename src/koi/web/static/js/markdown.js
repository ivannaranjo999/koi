// ---- Markdown reader (T-189): ticket text, handoffs, .md proof files and questions as formatted text.
// The text comes from agents: it only goes in through el() as text nodes, never as HTML. Tags in it stay
// visible text, only http(s) addresses become links, and images become links so nothing is loaded from outside.
const MD_DEPTH = 12;  // deeper quotes, lists or marks are shown as plain text
const MD_ITEM = /^( *)([-*+]|\d{1,9}[.)])( +|$)(.*)$/;
const MD_FENCE = /^ *(`{3,}|~{3,})([^`]*)$/;
const MD_RULE = /^ {0,3}([-*_])(?: *\1){2,} *$/;
const MD_HEAD = /^ {0,3}(#{1,6})(?: +(.*))?$/;
// Bounded lengths keep a long line with unmatched marks fast.
const MD_INLINE = new RegExp([
  /\\([!-\/:-@\[-`{-~])/,                                               // 1 escaped mark
  /(?<!`)(`{1,8})(?!`)([^]{1,2000}?)(?<!`)\2(?!`)/,                      // 2, 3 code
  /(!?)\[([^\[\]]{0,1000})\]\(<?([^\s()<>]{1,2000}(?:\([^\s()<>]{0,500}\)[^\s()<>]{0,500})?)>?(?: +"[^"]{0,300}")?\)/, // 4, 5, 6 link or image
  /<?\b(https?:\/\/[^\s<>`"|]{1,2000})>?/,                              // 7 bare address
  /(\*\*|~~)(?![\s\/.])([^]{1,2000}?)(?<=\S)\8(?!\*)/,                    // 8, 9 bold, struck; not the glob **/x
  /(?<![\w\/.*])(\*|_)(?![\s\/.*_])([^]{1,2000}?)(?<![\s*_])\10(?![\w*])/, // 10, 11 italic; not a*b, *.py or __init__
  /( {2,20}|\\)\n/,                                                       // 12 line break
].map(r=>r.source).join("|"), "g");
const MD_HEADS = ["mdh1","mdh2","mdh3","mdh4","mdh5","mdh6"];
const MD_TAGS = {"**":"strong", "~~":"del", "*":"em", "_":"em"};

function mdLink(url, kids){
  return /^https?:\/\//i.test(url) ? el("a",{href:url,target:"_blank",rel:"noopener noreferrer"}, ...kids) : null;
}
// Text with marks but no blocks (a question, a table cell) as nodes. Times in it follow the viewer's zone.
function mdInline(text, depth=0, linked=false){
  const s = String(text==null?"":text), out = [];
  if (depth>MD_DEPTH) return timeNodes(s);
  let at = 0;
  const inner = (t, inLink)=>mdInline(t, depth+1, linked||inLink);
  for (const m of s.matchAll(MD_INLINE)){
    let node, end = m.index+m[0].length;
    if (m[1]) node = m[1];
    else if (m[2]) node = el("code",{}, m[3].replace(/\n/g," ").replace(/^ (.*\S.*) $/,"$1"));
    else if (m[6]!==undefined){
      const name = m[5]||m[6], label = m[4] ? [name] : inner(name, true);
      node = (!linked && mdLink(m[6], label)) || [...label, name===m[6] ? "" : ` (${m[6]})`];  // a path stays readable
    }
    else if (m[7]){
      let url = m[7];
      while (/[.,;:!?'*_~]$/.test(url) || (url.endsWith(")") && url.split(")").length>url.split("(").length)) url = url.slice(0,-1);
      const rest = m[0].startsWith("<") && m[0].endsWith(">") ? "" : m[0].slice(m[0].indexOf(url)+url.length);
      node = [m[0].startsWith("<") && !m[0].endsWith(">") ? "<" : "", (!linked && mdLink(url, [url])) || url, rest];
    }
    else if (m[8]) node = el(MD_TAGS[m[8]],{}, ...inner(m[9]));
    else if (m[10]) node = el(MD_TAGS[m[10]],{}, ...inner(m[11]));
    else node = el("br");
    if (m.index>at) out.push(...timeNodes(s.slice(at, m.index)));
    out.push(...[node].flat().filter(n=>n!==""));
    at = end;
  }
  if (at<s.length) out.push(...timeNodes(s.slice(at)));
  return out;
}

const mdIndent = line => line.length - line.trimStart().length;
const mdCut = (line, n) => line.slice(Math.min(n, mdIndent(line)));
const mdCells = line => line.trim().replace(/^\|/,"").replace(/(?<!\\)\|$/,"").split(/(?<!\\)\|/).map(c=>c.trim().replace(/\\\|/g,"|"));
function mdIsTable(lines, i){
  const rule = lines[i+1];
  return lines[i].includes("|") && rule!==undefined && rule.includes("|") && rule.includes("-")
    && mdCells(rule).every(c=>/^:?-+:?$/.test(c)) && mdCells(rule).length===mdCells(lines[i]).length;
}
// A line that ends a paragraph. A number only does when the list starts at 1 ("in\n2026. Then" is prose).
function mdStarts(lines, i){
  const l = lines[i], item = MD_ITEM.exec(l);
  return MD_FENCE.test(l) || MD_RULE.test(l) || MD_HEAD.test(l) || /^ {0,3}>/.test(l) || mdIsTable(lines, i)
    || !!(item && item[4] && (!/^\d/.test(item[2]) || parseInt(item[2],10)===1));
}

function mdBlocks(lines, depth=0){
  if (depth>MD_DEPTH) return [el("p",{}, lines.join("\n"))];
  const out = [];
  for (let i=0; i<lines.length;){
    const line = lines[i];
    let m;
    if (!line.trim()) i++;
    else if ((m = MD_FENCE.exec(line))){
      const pad = mdIndent(line), code = [], mark = m[1];
      const ends = l => { const t = l.trim(); return t.length>=mark.length && t===mark[0].repeat(t.length); };
      for (i++; i<lines.length && !ends(lines[i]); i++) code.push(mdCut(lines[i], pad));
      i++;
      out.push(mdCode(code, m[2].trim().split(/\s+/)[0]));
    }
    else if (MD_RULE.test(line)){ out.push(el("hr")); i++; }
    else if ((m = MD_HEAD.exec(line))){  // the page's own titles are h1 and h2
      out.push(el("h"+Math.min(m[1].length+2, 6),{class:MD_HEADS[m[1].length-1]}, ...mdInline((m[2]||"").replace(/(^| +)#+ *$/,"")))); i++;
    }
    else if (/^ {0,3}>/.test(line)){
      const inner = [];
      for (; i<lines.length && lines[i].trim() && (/^ {0,3}>/.test(lines[i]) || !mdStarts(lines, i)); i++) inner.push(lines[i].replace(/^ {0,3}> ?/,""));
      out.push(el("blockquote",{}, ...mdBlocks(inner, depth+1)));
    }
    else if (mdIsTable(lines, i)){
      const side = mdCells(lines[i+1]).map(c=>/^:-*:$/.test(c) ? "center" : /:$/.test(c) ? "right" : null);
      const row = (l, tag) => { const c = mdCells(l); return el("tr",{}, ...side.map((s,n)=>el(tag,{style:s && `text-align:${s}`}, ...mdInline(c[n]||"")))); };
      const head = row(line, "th"), body = [];
      for (i+=2; i<lines.length && lines[i].trim() && (lines[i].includes("|") || !mdStarts(lines, i)); i++) body.push(row(lines[i], "td"));
      out.push(el("div",{class:"mdtable",tabindex:0,role:"group","aria-label":"Table"}, el("table",{}, el("thead",{}, head), body.length ? el("tbody",{}, ...body) : null)));
    }
    else if (MD_ITEM.test(line)){ const [list, next] = mdList(lines, i, depth); out.push(list); i = next; }
    else if (mdIndent(line)>=4){
      const code = [];
      for (; i<lines.length && (!lines[i].trim() || mdIndent(lines[i])>=4); i++) code.push(mdCut(lines[i], 4));
      while (!code[code.length-1].trim()) code.pop();
      out.push(mdCode(code));
    }
    else {
      const text = [line.trimStart()];
      for (i++; i<lines.length && lines[i].trim() && !mdStarts(lines, i); i++) text.push(lines[i].trimStart());
      out.push(el("p",{}, ...mdInline(text.join("\n").trimEnd())));
    }
  }
  return out;
}
function mdCode(lines, lang){
  return el("pre",{tabindex:0,"aria-label":lang ? `Code: ${lang}` : "Code"}, el("code",{}, lines.join("\n")));
}
// The list that starts at line i: [node, next line]. Two spaces are enough to nest, also under "1.".
function mdList(lines, i, depth){
  const first = MD_ITEM.exec(lines[i]), base = first[1].length, kind = m => /\d/.test(m[2]) ? "ol" : "ul";
  const items = [];
  while (i<lines.length){
    const m = MD_ITEM.exec(lines[i]);
    if (!m || m[1].length>=base+2 || m[1].length<base || kind(m)!==kind(first) || MD_RULE.test(lines[i])) break;
    const own = [m[4]], width = m[1].length+m[2].length+(m[3].length>4 ? 1 : m[3].length||1);
    let cut = 0, fence = (MD_FENCE.exec(m[4])||[])[1];
    fence = fence ? fence[0] : null;
    for (i++; i<lines.length; i++){
      const l = lines[i], pad = mdIndent(l);
      if (!l.trim()){
        let n = i+1;
        while (n<lines.length && !lines[n].trim()) n++;
        if (n<lines.length && mdIndent(lines[n])>=base+2){ own.push(""); continue; }
        break;
      }
      if (pad<base+2 && (fence || !own[own.length-1].trim() || MD_ITEM.test(l) || mdStarts(lines, i))) break;
      if (!cut && pad>=base+2) cut = Math.min(width, pad);
      const f = MD_FENCE.exec(l);
      if (f) fence = !fence ? f[1][0] : fence===f[1][0] ? null : fence;
      own.push(mdCut(l, cut||width));
    }
    items.push(mdItem(own, depth));
    let n = i;  // blank lines between items
    while (n<lines.length && !lines[n].trim()) n++;
    if (n>i && n<lines.length && MD_ITEM.test(lines[n])) i = n;
  }
  const start = parseInt(first[2],10);
  return [el(kind(first),{start:start>=0 && start!==1 ? start : null}, ...items), i];
}
function mdItem(lines, depth){
  const task = /^\[([ xX])\] +/.exec(lines[0]);
  if (!task) return el("li",{}, ...mdBlocks(lines, depth+1));
  const done = task[1]!==" ";
  const box = el("span",{class:"mdbox"+(done?" on":""),role:"img","aria-label":done?"done":"open"}, done?"✓":"");
  return el("li",{class:"task"}, box, el("div",{}, ...mdBlocks([lines[0].slice(task[0].length), ...lines.slice(1)], depth+1)));
}

// A whole markdown document as one node. A front matter header stays as it is written.
function mdView(text){
  const [front, body] = splitFront(String(text==null?"":text).replace(/\r\n?/g,"\n"));
  const lines = body.split("\n").map(l=>l.replace(/^[ \t]+/, w=>w.replace(/\t/g,"    ")));
  return el("div",{class:"md"}, front ? mdCode(front.split("\n"), "header") : null, ...mdBlocks(lines));
}
