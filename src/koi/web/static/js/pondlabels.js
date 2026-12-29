// ---- Where the pond's labels go. Pure: boxes in, places out. Labels never cover each other or the text.
const LABEL_GAP = 4;
function labelFree(x, y, w, h, taken){
  const e = .01;
  return taken.every(r=>x + w + LABEL_GAP <= r.x0 + e || x + e >= r.x1 + LABEL_GAP || y + h + LABEL_GAP <= r.y0 + e || y + e >= r.y1 + LABEL_GAP);
}
// The free place nearest to the one under the fish. A label that is still near stays where it was, so it does not jitter.
// Every free place can be slid left and up until it touches the area or a box, so these candidates miss none.
function labelSpot(item, [w, h], area, taken, reach){
  const inX = x=>Math.max(area.x0, Math.min(area.x1 - w, x)), inY = y=>Math.max(area.y0, Math.min(area.y1 - h, y));
  const fits = (x, y)=>x >= area.x0 && y >= area.y0 && x + w <= area.x1 && y + h <= area.y1 && labelFree(x, y, w, h, taken);
  const px = inX(item.x - w / 2), py = inY(item.y), far = (x, y)=>Math.hypot(x - px, y - py);
  if (item.prev && far(...item.prev) <= 100 && fits(...item.prev)) return item.prev;
  if (fits(px, py)) return [px, py];
  const xs = [px, area.x0, ...taken.flatMap(r=>[r.x1 + LABEL_GAP, r.x0 - LABEL_GAP - w])];
  const ys = [py, area.y0, ...taken.flatMap(r=>[r.y1 + LABEL_GAP, r.y0 - LABEL_GAP - h])];
  let best = null, near = reach;
  for (const x of xs) for (const y of ys){
    const d = far(x, y);
    if (d <= near && fits(x, y)){ best = [x, y]; near = d; }
  }
  return best;
}
const TIE_FROM = 36;  // a label this far from its fish's middle gets a line to it
// The line from a label (box) to its fish (its middle): {x, y, length, angle}, from the label's edge; null when
// the label is near enough to speak for itself.
function labelTie(box, [fx, fy]){
  const x = Math.max(box.x0, Math.min(box.x1, fx)), y = Math.max(box.y0, Math.min(box.y1, fy));
  const length = Math.hypot(fx - x, fy - y);
  return length > TIE_FROM ? {x, y, length, angle:Math.atan2(fy - y, fx - x)} : null;
}
// items: {x, y (wanted top centre), full:[w,h], short:[w,h], prev:[x,y]|null,
// body (the box of its fish, optional)}; blocked: boxes {x0,y0,x1,y1}.
// All labels are full when each finds room near its fish, else all are short (ticket and role).
function placeLabels(items, area, blocked){
  const bodies = items.map(item=>item.body).filter(Boolean);
  const pass = (size, reach, from = items)=>{
    const taken = blocked.slice();
    return from.map(item=>{
      // first a place that covers no fish either; near its own fish, else the fish give way to the words only
      const at = bodies.length && labelSpot(item, item[size], area, taken.concat(bodies), Math.min(reach, 150))
        || labelSpot(item, item[size], area, taken, reach);
      if (at) taken.push({x0:at[0], y0:at[1], x1:at[0] + item[size][0], y1:at[1] + item[size][1]});
      return at ? {x:at[0], y:at[1], short:size === "short", hidden:false} : {x:0, y:0, short:true, hidden:true};
    });
  };
  const all = places=>places.every(p=>!p.hidden);
  const full = pass("full", 180);
  if (all(full)) return full;
  const short = pass("short", Infinity);
  // Scattered labels can leave gaps too small for the last ones (narrow phones): then pack them from the top left.
  return all(short) ? short : pass("short", Infinity, items.map(item=>({...item, x:area.x0, y:area.y0, prev:null})));
}
