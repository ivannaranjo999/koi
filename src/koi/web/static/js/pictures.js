// Picture viewer over the page: the screenshots of one agent run, opened from the kAI terminal (js/kai.js).
const pics = {files:[], at:0, url:null};

// A path to a run's screenshot, as kAI writes it: [~/.koi/]state/projects/NAME/runs/01996-T-475-uiux/out/shots/home.png
const PIC_PATH = /(?:state\/)?projects\/([^\/\s]+)\/runs\/0*(\d+)-[^\/\s]+\/out\/shots\/([^\/\s]+?\.(?:png|jpe?g|webp))/gi;

async function picOpen(project, run, file){
  const base = `/api/projects/${encodeURIComponent(project)}/runs/${run}/shots`;
  pics.url = f => base + "/" + encodeURIComponent(f);
  pics.files = [file]; pics.at = 0;
  picShow();
  if (!$("#picView").open) $("#picView").showModal();
  try {
    const {files} = await api(base);
    if (pics.files[pics.at] !== file || pics.url(file) !== base + "/" + encodeURIComponent(file) || !files.includes(file)) return;
    pics.files = files; pics.at = files.indexOf(file);
    picCount();
  } catch (e) { /* the one picture is still shown */ }
}

function picCount(){
  $("#picName").textContent = pics.files[pics.at] + (pics.files.length > 1 ? ` (${pics.at + 1} of ${pics.files.length})` : "");
  $("#picPrev").hidden = $("#picNext").hidden = pics.files.length < 2;
}

function picShow(){
  const file = pics.files[pics.at], img = $("#picImg");
  $("#picMsg").hidden = true; img.hidden = false;
  img.alt = file; img.src = pics.url(file);
  $("#picLink").href = pics.url(file);
  picCount();
}

function picStep(by){
  if (pics.files.length < 2) return;
  pics.at = (pics.at + by + pics.files.length) % pics.files.length;
  picShow();
}

$("#picImg").addEventListener("error", () => { $("#picImg").hidden = true; $("#picMsg").hidden = false; });
$("#picPrev").addEventListener("click", () => picStep(-1));
$("#picNext").addEventListener("click", () => picStep(1));
$("#picClose").addEventListener("click", () => $("#picView").close());
$("#picView").addEventListener("click", e => { if (e.target.id === "picView" || e.target.id === "picStage") $("#picView").close(); });
$("#picView").addEventListener("keydown", e => {
  e.stopPropagation();  // the page's shortcuts stay quiet
  if (e.key === "ArrowLeft") picStep(-1);
  if (e.key === "ArrowRight") picStep(1);
});
