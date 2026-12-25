// ---- The empty state of the Board place.
const LILY_SVG = '<svg class="lilysvg" viewBox="0 0 64 40" focusable="false" aria-hidden="true"><ellipse class="leaf" cx="32" cy="28" rx="26" ry="9"/><path class="st" d="M32 28l16-10" stroke-width="3"/><circle class="p" cx="32" cy="14" r="6"/><circle class="c" cx="32" cy="14" r="2.4"/></svg>';
function lilyPad(){ const e = el("span",{class:"lilypad","aria-hidden":"true"}); e.innerHTML = LILY_SVG; return e; }
// Empty state: a lily pad and one plain sentence.
function emptyState(text){ return el("div",{class:"empty lily"}, lilyPad(), el("p",{}, text)); }
