// Main page logic: PDF library (multi-upload), asking, rendering answers by question type.
const $ = (id) => document.getElementById(id);
const CSRF = document.querySelector('meta[name="csrf-token"]').content;
const dropZone = $("drop-zone"), fileInput = $("file-input");
let docs = [];                 // [{id, filename, pages, words}]
const selected = new Set();    // ids of the documents that are searched

// ---------------------------------------------------------------- helpers
function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
const viewAttr = (o) => escapeHtml(JSON.stringify(o));      // JSON safely placed inside an HTML attribute
const shorten = (s, n = 26) => (s.length > n ? s.slice(0, n - 1) + "…" : s);
const multi = () => docs.length > 1;
const api = (url, opts = {}) => fetch(url, { ...opts, headers: { "X-CSRF-Token": CSRF, ...(opts.headers || {}) } });
function setStatus(msg, cls) { const el = $("upload-status"); el.textContent = msg; el.className = "status " + cls; }

// ---------------------------------------------------------------- library
async function loadDocs() {
  const res = await api("/documents");
  if (res.status === 401) return (window.location = "/login");
  docs = (await res.json()).documents;
  docs.forEach((d) => selected.add(d.id));
  renderLibrary(); updateScope();
}

function renderLibrary() {
  const box = $("library");
  if (!docs.length) { box.innerHTML = '<div class="lib-empty">No documents yet. Upload a PDF to begin.</div>'; return; }
  const allOn = docs.every((d) => selected.has(d.id));
  box.innerHTML =
    `<div class="lib-head"><span>Your documents (${docs.length})</span>
       <label class="check"><input type="checkbox" id="select-all" ${allOn ? "checked" : ""}> Search all</label></div>
     <ul class="doc-list">` +
    docs.map((d) => `
      <li class="doc-item">
        <label class="doc-check"><input type="checkbox" data-id="${d.id}" ${selected.has(d.id) ? "checked" : ""}>
          <span class="doc-name" title="${escapeHtml(d.filename)}">${escapeHtml(d.filename)}</span></label>
        <span class="doc-meta">${d.pages} page${d.pages === 1 ? "" : "s"} · ${d.words.toLocaleString()} words</span>
        <span class="doc-actions">
          <button type="button" class="mini-btn" data-view="${viewAttr({ doc_id: d.id, page: 1, highlights: [], title: d.filename })}">View</button>
          <button type="button" class="mini-btn danger" data-del="${d.id}">Delete</button>
        </span>
      </li>`).join("") + "</ul>";
}

$("library").addEventListener("change", (e) => {
  if (e.target.id === "select-all") {
    selected.clear(); if (e.target.checked) docs.forEach((d) => selected.add(d.id));
    renderLibrary();
  } else if (e.target.dataset.id) {
    const id = +e.target.dataset.id;
    e.target.checked ? selected.add(id) : selected.delete(id);
    $("select-all").checked = docs.every((d) => selected.has(d.id));
  }
  updateScope();
});

$("library").addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-del]");
  if (!btn) return;
  const d = docs.find((x) => x.id === +btn.dataset.del);
  if (!d || !confirm(`Delete "${d.filename}"? It will also be removed from search.`)) return;
  const res = await api(`/documents/${d.id}/delete`, { method: "POST" });
  if (!res.ok) return setStatus("Could not delete the document.", "error");
  docs = docs.filter((x) => x.id !== d.id); selected.delete(d.id);
  renderLibrary(); updateScope(); setStatus(`"${d.filename}" deleted.`, "ok");
});

function updateScope() {
  const chosen = docs.filter((d) => selected.has(d.id));
  const on = chosen.length > 0;
  $("ask-card").classList.toggle("disabled", !on);
  ["question", "top-k", "ask-btn"].forEach((id) => ($(id).disabled = !on));
  const pages = chosen.reduce((a, d) => a + d.pages, 0);
  $("scope").innerHTML = on
    ? `Searching in <b>${chosen.length}</b> of ${docs.length} document${docs.length === 1 ? "" : "s"} · ${pages} pages`
    : "Select at least one document above to start asking questions.";
}

// ---------------------------------------------------------------- upload (one or many PDFs)
dropZone.addEventListener("dragover", (e) => { e.preventDefault(); dropZone.classList.add("over"); });
dropZone.addEventListener("dragleave", () => dropZone.classList.remove("over"));
dropZone.addEventListener("drop", (e) => { e.preventDefault(); dropZone.classList.remove("over"); uploadFiles(e.dataTransfer.files); });
fileInput.addEventListener("change", () => uploadFiles(fileInput.files));

async function uploadFiles(fileList) {
  const files = Array.from(fileList);
  if (!files.length) return;
  let ok = 0; const errors = [];
  for (let i = 0; i < files.length; i++) {
    const f = files[i];
    setStatus(`Extracting text from "${f.name}" (${i + 1}/${files.length}) ...`, "");
    const form = new FormData(); form.append("pdf", f);
    try {
      const res = await api("/upload", { method: "POST", body: form });
      if (res.status === 401) return (window.location = "/login");
      const data = await res.json();
      if (!res.ok) { errors.push(data.error); continue; }
      docs.push(data.document); selected.add(data.document.id); ok++;
      renderLibrary(); updateScope();
    } catch (err) { errors.push(`${f.name}: upload failed`); }
  }
  fileInput.value = "";
  if (errors.length) setStatus((ok ? `✔ ${ok} added.  ` : "") + errors.join("  ·  "), "error");
  else setStatus(`✔ ${ok} PDF${ok === 1 ? "" : "s"} added. Ask your questions below.`, "ok");
  if (ok) $("question").focus();
}

// ---------------------------------------------------------------- ask
$("ask-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const question = $("question").value.trim();
  if (question) await ask(question);
});

async function ask(question) {
  $("ask-btn").disabled = true;
  try {
    const res = await api("/ask", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ doc_ids: Array.from(selected), question, top_k: +$("top-k").value }),
    });
    if (res.status === 401) return (window.location = "/login");
    const data = await res.json();
    renderResult(question, res.ok ? data : { found: false, message: data.error });
    addChip(question);
    $("question").value = "";
  } catch (err) {
    renderResult(question, { found: false, message: "Request failed: " + err });
  } finally {
    updateScope();
  }
}

// ---------------------------------------------------------------- render answers
function sourcesHtml(els) {
  const groups = new Map();
  els.forEach((e) => {
    const k = e.doc_id + ":" + e.page;
    if (!groups.has(k)) groups.set(k, { doc_id: e.doc_id, page: e.page, title: e.doc_name, highlights: [] });
    const g = groups.get(k); if (!g.highlights.includes(e.hl)) g.highlights.push(e.hl);
  });
  return [...groups.values()].map((g) =>
    `<button type="button" class="src-btn" data-view="${viewAttr(g)}" title="Open the PDF page with the answer highlighted">📄 ${multi() ? escapeHtml(shorten(g.title)) + " · " : ""}Page ${g.page}</button>`).join("");
}

function renderResult(question, d) {
  const div = document.createElement("div");
  div.className = "result";
  let head = `<div class="q">❓ ${escapeHtml(question)}${d.found ? `<span class="qt-badge qt-${d.qtype}">${escapeHtml(d.qtype_label)}</span>` : ""}</div>`;
  if (!d.found) {
    div.innerHTML = head + `<div class="notfound">${escapeHtml(d.message)}</div>`;
    $("results").prepend(div); return;
  }

  let body, els;
  if (d.qtype === "comparison" && d.columns.length) {
    els = d.columns.flatMap((c) => c.items).concat(d.direct);
    body = `<div class="compare">` + d.columns.map((c) => `
        <div class="col"><h4>${escapeHtml(c.title)}</h4>
          ${c.items.length ? c.items.map((e) => `<p>${e.html}</p>`).join("") : '<p class="muted">Nothing found about this in the selected documents.</p>'}
          <div class="col-src">${sourcesHtml(c.items)}</div></div>`).join("") + `</div>`;
    if (d.direct.length)
      body += `<div class="direct"><h4>Direct comparison</h4>${d.direct.map((e) => `<p>${e.html}</p>`).join("")}
               <div class="col-src">${sourcesHtml(d.direct)}</div></div>`;
  } else if (d.items.length) {
    els = (d.intro ? [d.intro] : []).concat(d.items);
    body = `<div class="answer">${d.intro ? `<p class="intro">${d.intro.html}</p>` : ""}
            <ul class="answer-list">${d.items.map((e) => `<li>${e.html}</li>`).join("")}</ul></div>`;
  } else {
    els = d.sentences;
    body = `<div class="answer">${d.sentences.map((e) => `<span>${e.html}</span>`).join(" ")}</div>`;
  }

  const passages = d.passages.map((p, i) => `
    <div class="passage">
      <div class="head"><span>#${i + 1} · ${multi() ? escapeHtml(shorten(p.doc_name)) + " · " : ""}Page ${p.page}</span>
        <span>Relevance ${p.score}%
          <button type="button" class="src-btn" data-view="${viewAttr({ doc_id: p.doc_id, page: p.page, highlights: [p.raw], title: p.doc_name })}">View</button></span></div>
      <div class="bar"><span style="width:${Math.min(p.score * 2, 100)}%"></span></div>
      ${p.html}
    </div>`).join("");

  div.innerHTML = head + body +
    `<div class="meta"><span>Confidence ${d.confidence}%</span>${sourcesHtml(els)}</div>
     <h3>Source passages</h3>${passages}`;
  $("results").prepend(div);       // newest first
}

// ---------------------------------------------------------------- recent questions
function addChip(q) {
  const old = Array.from($("history").children).find((c) => c.textContent === q);
  if (old) old.remove();
  const chip = document.createElement("span");
  chip.className = "chip"; chip.textContent = q; chip.title = "Ask again";
  chip.onclick = () => ask(q);
  $("history").prepend(chip);
}
async function loadRecent() {
  try {
    const res = await api("/history/recent");
    if (!res.ok) return;
    (await res.json()).questions.reverse().forEach(addChip);
  } catch (e) {}
}

loadDocs(); loadRecent();
