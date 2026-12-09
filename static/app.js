// Main page logic: document library (multi-upload), asking, rendering answers by question type.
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
const isPdf = (filename) => /\.pdf$/i.test(filename);
const sourceUnitLabel = (filename) => /\.pdf$/i.test(filename) ? "Page" : /\.pptx$/i.test(filename) ? "Slide" : "Section";
const api = (url, opts = {}) => fetch(url, { ...opts, headers: { "X-CSRF-Token": CSRF, ...(opts.headers || {}) } });
function setStatus(msg, cls) { const el = $("upload-status"); el.textContent = msg; el.className = "status " + cls; }
let chatHistory = [], chatScope = null, chatBusy = false;

function resetChat() {
  chatHistory = [];
  $("chat-messages").innerHTML = '<p class="chat-empty">Ask anything. Select documents above to add relevant excerpts as context.</p>';
  $("chat-status").textContent = "Free-only OpenRouter models · daily limits apply. Requires OPENROUTER_API_KEY.";
  $("chat-status").className = "chat-status";
}

function syncChatScope(chosen) {
  const key = chosen.map((d) => d.id).sort((a, b) => a - b).join(",");
  if (chatScope === null && key) resetChat();
  else if (chatScope !== null && key !== chatScope) resetChat();
  chatScope = key;
  $("chat-card").classList.remove("disabled");
  $("chat-question").disabled = chatBusy;
  $("chat-send").disabled = chatBusy;
  $("chat-clear").disabled = chatBusy;
}

function addChatMessage(role, content, citations = [], suggestions = []) {
  const empty = $("chat-messages").querySelector(".chat-empty");
  if (empty) empty.remove();
  const isUser = role === "user";
  const citationHtml = citations.length
    ? `<div class="chat-citations"><b>Sources:</b> ${citations.map((source) => {
      const label = `${escapeHtml(source.doc_name)} · ${escapeHtml(source.location)}`;
      if (isPdf(source.doc_name)) {
        return `<button type="button" class="chat-source" data-view="${viewAttr({
          doc_id: source.doc_id, page: source.page, highlights: [], title: source.doc_name,
        })}">${label}</button>`;
      }
      return `<a class="chat-source" href="/documents/${source.doc_id}/download">${label}</a>`;
    }).join(" · ")}</div>`
    : "";
  const suggestionHtml = !isUser && suggestions.length
    ? `<div class="chat-suggestions"><b>Explore next:</b>${suggestions.map((suggestion) =>
      `<button type="button" class="chat-suggestion" data-chat-suggestion="${escapeHtml(suggestion)}">${escapeHtml(suggestion)}</button>`
    ).join("")}</div>`
    : "";
  $("chat-messages").insertAdjacentHTML("beforeend", `
    <article class="chat-message ${isUser ? "user" : "assistant"}">
      <b>${isUser ? "You" : "DocSense AI"}</b>
      <p>${escapeHtml(content)}</p>${citationHtml}${suggestionHtml}
    </article>`);
  $("chat-messages").scrollTop = $("chat-messages").scrollHeight;
}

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
  if (!docs.length) { box.innerHTML = '<div class="lib-empty">No documents yet. Upload a document to begin.</div>'; return; }
  const allOn = docs.every((d) => selected.has(d.id));
  box.innerHTML =
    `<div class="lib-head"><span>Your documents (${docs.length})</span>
       <label class="check"><input type="checkbox" id="select-all" ${allOn ? "checked" : ""}> Search all</label></div>
     <ul class="doc-list">` +
    docs.map((d) => `
      <li class="doc-item">
        <label class="doc-check"><input type="checkbox" data-id="${d.id}" ${selected.has(d.id) ? "checked" : ""}>
          <span class="doc-name" title="${escapeHtml(d.filename)}">${escapeHtml(d.filename)}</span></label>
        <span class="doc-meta">${d.pages} ${escapeHtml(d.unit_label || sourceUnitLabel(d.filename)).toLowerCase()}${d.pages === 1 ? "" : "s"} · ${d.words.toLocaleString()} words</span>
        <span class="doc-actions">
          ${isPdf(d.filename)
            ? `<button type="button" class="mini-btn" data-view="${viewAttr({ doc_id: d.id, page: 1, highlights: [], title: d.filename })}">View</button>`
            : `<a class="mini-btn" href="/documents/${d.id}/download">Download</a>`}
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
  syncChatScope(chosen);
  const units = chosen.reduce((a, d) => a + d.pages, 0);
  loadSuggestions();
  $("scope").innerHTML = on
    ? `Searching in <b>${chosen.length}</b> of ${docs.length} document${docs.length === 1 ? "" : "s"} · ${units} source units`
    : "Select at least one document above to start asking questions.";
}

// ---------------------------------------------------------------- general AI chat
$("chat-clear").addEventListener("click", resetChat);
$("chat-messages").addEventListener("click", (e) => {
  const suggestion = e.target.closest("[data-chat-suggestion]");
  if (!suggestion || chatBusy) return;
  $("chat-question").value = suggestion.dataset.chatSuggestion;
  $("chat-form").requestSubmit();
});
$("chat-question").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
    e.preventDefault();
    $("chat-form").requestSubmit();
  }
});
$("chat-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const question = $("chat-question").value.trim();
  if (!question || chatBusy) return;

  const scopeAtRequest = Array.from(selected).sort((a, b) => a - b).join(",");
  const docIdsAtRequest = Array.from(selected);
  const priorHistory = chatHistory.slice();
  addChatMessage("user", question);
  $("chat-question").value = "";
  $("chat-status").textContent = docIdsAtRequest.length
    ? "Checking selected documents and preparing an answer..."
    : "Preparing an answer...";
  $("chat-status").className = "chat-status";
  chatBusy = true;
  syncChatScope(docs.filter((d) => selected.has(d.id)));
  try {
    const res = await api("/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ doc_ids: docIdsAtRequest, question, history: priorHistory }),
    });
    const data = await res.json();
    if (scopeAtRequest !== Array.from(selected).sort((a, b) => a - b).join(",")) return;
    if (!res.ok) {
      $("chat-status").textContent = data.error || "The chatbot could not answer.";
      $("chat-status").className = "chat-status error";
      return;
    }
    addChatMessage("assistant", data.answer, data.citations || [], data.suggestions || []);
    chatHistory.push({ role: "user", content: question }, { role: "assistant", content: data.answer });
    chatHistory = chatHistory.slice(-8);
    $("chat-status").textContent = "Answered from general knowledge, with relevant selected-document context when available.";
  } catch (err) {
    if (scopeAtRequest === Array.from(selected).sort((a, b) => a - b).join(",")) {
      $("chat-status").textContent = "Could not reach DocSense. Check your connection and try again.";
      $("chat-status").className = "chat-status error";
    }
  } finally {
    chatBusy = false;
    syncChatScope(docs.filter((d) => selected.has(d.id)));
  }
});

// ---------------------------------------------------------------- upload (one or many documents)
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
    const form = new FormData(); form.append("document", f);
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
  else setStatus(`✔ ${ok} document${ok === 1 ? "" : "s"} added. Ask your questions below.`, "ok");
  if (ok) $("question").focus();
}

// ---------------------------------------------------------------- ask
$("ask-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const question = $("question").value.trim();
  if (question) await ask(question);
});

async function ask(question, exact = false) {
  $("ask-btn").disabled = true;
  try {
    const res = await api("/ask", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ doc_ids: Array.from(selected), question, top_k: +$("top-k").value, exact }),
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
  return [...groups.values()].map((g) => {
    const label = `${multi() ? escapeHtml(shorten(g.title)) + " · " : ""}${sourceUnitLabel(g.title)} ${g.page}`;
    return isPdf(g.title)
      ? `<button type="button" class="src-btn" data-view="${viewAttr(g)}" title="Open the PDF page with the answer highlighted">📄 ${label}</button>`
      : `<a class="src-btn" href="/documents/${g.doc_id}/download" title="Download the source document">📄 ${label}</a>`;
  }).join("");
}

function renderResult(question, d) {
  const div = document.createElement("div");
  div.className = "result";
  let head = `<div class="q">❓ ${escapeHtml(question)}${d.found ? `<span class="qt-badge qt-${d.qtype}">${escapeHtml(d.qtype_label)}</span>` : ""}</div>`;
  let shown = d.corrected ? escapeHtml(d.corrected) : "";
  (d.fixes || []).forEach(([, fixed]) => { shown = shown.replace(new RegExp("\\b" + fixed.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "\\b"), "<b>$&</b>"); });
  const notice = d.corrected
    ? `<div class="notice">Showing results for ${shown}. <button type="button" class="link-btn" data-exact="${escapeHtml(question)}">Search instead for “${escapeHtml(question)}”</button></div>` : "";
  if (!d.found) {
    div.innerHTML = head + notice + `<div class="notfound">${escapeHtml(d.message)}</div>`;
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
      <div class="head"><span>#${i + 1} · ${multi() ? escapeHtml(shorten(p.doc_name)) + " · " : ""}${sourceUnitLabel(p.doc_name)} ${p.page}</span>
        <span>Relevance ${p.score}%
          ${isPdf(p.doc_name)
            ? `<button type="button" class="src-btn" data-view="${viewAttr({ doc_id: p.doc_id, page: p.page, highlights: [p.raw], title: p.doc_name })}">View</button>`
            : `<a class="src-btn" href="/documents/${p.doc_id}/download">Download</a>`}</span></div>
      <div class="bar"><span style="width:${Math.min(p.score * 2, 100)}%"></span></div>
      ${p.html}
    </div>`).join("");

  div.dataset.plain = plainAnswer(d);
  const syn = d.expanded && d.expanded.length ? `<span class="syn">Also searched: ${escapeHtml(d.expanded.join(", "))}</span>` : "";
  const fb = `<div class="fb" data-hid="${d.history_id}"><span>Was this helpful?</span>
      <button type="button" class="fb-btn" data-v="1" title="Helpful">👍</button>
      <button type="button" class="fb-btn" data-v="-1" title="Not helpful">👎</button>
      <button type="button" class="fb-btn copy" data-copy title="Copy the answer">Copy</button><span class="fb-msg"></span></div>`;
  div.innerHTML = head + notice + body +
    `<div class="meta"><span>Confidence ${d.confidence}%</span>${syn}${sourcesHtml(els)}</div>${fb}
     <h3>Source passages</h3>${passages}`;
  $("results").prepend(div);       // newest first
}

function plainAnswer(d) {
  if (d.columns && d.columns.length)
    return d.columns.map((c) => c.title + ": " + c.items.map((e) => e.text).join(" ")).concat(d.direct.map((e) => "Both: " + e.text)).join("\n");
  if (d.items && d.items.length) return (d.intro ? d.intro.text + "\n" : "") + d.items.map((e) => "\u2022 " + e.text).join("\n");
  return d.sentences.map((e) => e.text).join(" ");
}

// thumbs up/down, copy, "search instead for ..." (event delegation on the results area)
$("results").addEventListener("click", async (e) => {
  const exact = e.target.closest("[data-exact]");
  if (exact) { ask(exact.dataset.exact, true); return; }
  const result = e.target.closest(".result");
  const copyBtn = e.target.closest("[data-copy]");
  if (copyBtn && result) {
    try { await navigator.clipboard.writeText(result.dataset.plain); }
    catch (err) { const t = document.createElement("textarea"); t.value = result.dataset.plain; document.body.appendChild(t); t.select(); document.execCommand("copy"); t.remove(); }
    copyBtn.textContent = "Copied ✓"; setTimeout(() => (copyBtn.textContent = "Copy"), 1500); return;
  }
  const fbBtn = e.target.closest(".fb-btn[data-v]");
  if (fbBtn) {
    const box = fbBtn.closest(".fb"), already = fbBtn.classList.contains("on"), value = already ? 0 : +fbBtn.dataset.v;
    const res = await api("/feedback", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ history_id: +box.dataset.hid, value }) });
    if (!res.ok) return;
    box.querySelectorAll(".fb-btn[data-v]").forEach((b) => b.classList.toggle("on", value !== 0 && +b.dataset.v === value));
    box.querySelector(".fb-msg").textContent = value === 1 ? "Thanks!" : value === -1 ? "Thanks, we'll improve." : "";
  }
});

// ---------------------------------------------------------------- "Try asking" + auto-complete
let suggestTimer = null;
function loadSuggestions() {
  clearTimeout(suggestTimer);
  suggestTimer = setTimeout(async () => {
    const ids = Array.from(selected);
    if (!ids.length) { $("try-row").hidden = true; $("q-suggest").innerHTML = ""; return; }
    try {
      const res = await api("/suggestions?ids=" + ids.join(","));
      if (!res.ok) return;
      const d = await res.json();
      $("q-suggest").innerHTML = d.autocomplete.map((q) => `<option value="${escapeHtml(q)}"></option>`).join("");
      $("try-chips").innerHTML = d.try_asking.map((q) => `<button type="button" class="try-chip">${escapeHtml(q)}</button>`).join("");
      $("try-row").hidden = !d.try_asking.length;
    } catch (e) {}
  }, 250);
}
$("try-row").addEventListener("click", (e) => { const c = e.target.closest(".try-chip"); if (c) { $("question").value = c.textContent; ask(c.textContent); } });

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
