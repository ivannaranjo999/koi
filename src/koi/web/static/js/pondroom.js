// ---- Where the pond's fish may swim. Pure: the stage and the box of the words in, free water out.
// The words are the state sentence and the idea box: no fish and no label is ever under them.
const ROOM_GAP = 16;
const ROOM_SIDE = 200;  // water beside the words counts from this width on
const ROOM_LABEL = 48;  // kept free under the fish of a room, so a label does not have to sit on its fish
// The one box around the words; null when there are none.
function pondWords(boxes){
  if (!boxes.length) return null;
  return {x0:Math.min(...boxes.map(b=>b.x0)), y0:Math.min(...boxes.map(b=>b.y0)),
          x1:Math.max(...boxes.map(b=>b.x1)), y1:Math.max(...boxes.map(b=>b.y1))};
}
// The free rectangles [x0, y0, x1, y1]: beside the words, above and below them. They never overlap.
function pondRooms(width, height, words){
  if (!words) return [[0, 0, width, height]];
  const edge = words.x1 + ROOM_GAP, side = width - edge >= ROOM_SIDE, left = side ? edge : width;
  const rooms = [[0, 0, left, words.y0 - ROOM_GAP], [0, words.y1 + ROOM_GAP, left, height]];
  if (side) rooms.push([edge, 0, width, height]);
  return rooms.filter(r=>r[2] - r[0] >= 120 && r[3] - r[1] >= 90);
}
// How high the water must be so that n fish and their labels fit; a phone page grows and scrolls for this.
function pondNeed(n, width){
  if (!n) return 0;
  if (width < 500 && n <= 3) return Math.max(180, n * 160 + ROOM_LABEL);  // one column, see pondZone
  return Math.ceil(n / Math.max(1, Math.floor(width / 125))) * 120 + ROOM_LABEL;
}
// One room for each of n fish: the next fish goes where it has the most water.
function pondShare(n, rooms){
  const count = rooms.map(()=>0), area = r=>(r[2] - r[0]) * (r[3] - r[1]);
  return [...Array(n)].map(()=>{
    let best = 0;
    rooms.forEach((r, i)=>{ if (area(r) / (count[i] + 1) > area(rooms[best]) / (count[best] + 1)) best = i; });
    return count[best]++, best;
  });
}
// The part of a room the fish themselves use.
function pondSwim([x0, y0, x1, y1]){ return [x0, y0, x1, Math.max(y0 + 60, y1 - ROOM_LABEL)]; }
// Where fish i of n in one room starts: one cell of a grid, and the cell's smaller side. Its goals are anywhere
// in the room (fishAim).
function pondZone(i, n, [x0, y0, x1, y1]){
  const w = x1 - x0, h = y1 - y0;
  // a few fish in narrow water swim one under the other: a label is as wide as half a phone
  const cols = w < 500 && n <= 3 ? 1 : Math.max(1, Math.min(n, Math.round(Math.sqrt(n * w / h)))), rows = Math.ceil(n / cols);
  const cw = w / cols, rh = h / rows, x = x0 + (i % cols) * cw, y = y0 + Math.floor(i / cols) * rh;
  // one column: the fish stays high and swims mostly sideways, so its label has the water under it
  const [top, low] = w < 500 && cols === 1 && n > 1 ? [.22, .34] : [.3, .7];
  return {zone:[x + cw * .3, y + rh * top, x + cw * .7, y + rh * low], size:Math.min(cw, rh) * (w < 500 && cols === 1 && n > 1 ? .8 : 1)};
}
// The size of a fish: by its cell, and small enough that it can turn round in the height of its room.
function pondSize(scale, size, [, y0, , y1]){ return Math.max(.22, Math.min(scale, size / 200, (y1 - y0) / 280)); }
