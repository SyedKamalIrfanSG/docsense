// Quiz Master: setup -> questions (one by one, instant feedback) -> result + review.
const $ = (id) => document.getElementById(id);
const CSRF = document.querySelector('meta[name="csrf-token"]').content;
const api = (url, body) => fetch(url, { method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": CSRF }, body: JSON.stringify(body || {}) });
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const viewAttr = (o) => esc(JSON.stringify(o));
const sourceUnitLabel = (filename) => /\.pdf$/i.test(filename) ? "page" : /\.pptx$/i.test(filename) ? "slide" : "section";
const pick = (a) => a[Math.floor(Math.random() * a.length)];
const SECONDS = 30;

const SAY = {
  start: ["Here we go. Take your time!", "Ready? Let's see what you know.", "Good luck. I'm rooting for you!"],
  right: ["Spot on!", "Correct, nice work!", "You've got it!", "Exactly right!", "Sharp thinking!"],
  wrong: ["Not quite. Have a look at the explanation.", "Close, but no. Check the source below.", "Let's learn from this one.", "Good try. Now you'll remember it!"],
  time: ["Time's up! Here's the answer.", "Out of time. Don't worry, read on."],
};
const VERDICT = [[90, "Outstanding!", "You really know this material."], [70, "Great job!", "You have a solid grasp of the document."],
                 [50, "Good effort!", "A bit more practice and you'll master it."], [0, "Keep practising!", "Read the explanations below, then try again."]];

let docs = [], state = null, settings = null, timer = null;

// ---------------------------------------------------------------- setup
async function loadDocs() {
  const res = await fetch("/documents", { headers: { "X-CSRF-Token": CSRF } });
  if (res.status === 401) return (location = "/login");
  docs = (await res.json()).documents;
  const box = $("quiz-docs");
  if (!docs.length) {
    box.innerHTML = '<div class="lib-empty">You have no documents yet. <a class="link-purple" href="/">Upload one on the home page</a> to start a quiz.</div>';
    return;
  }
  box.innerHTML = docs.map((d) => `
    <label class="qdoc"><input type="checkbox" value="${d.id}" checked>
      <span class="qdoc-name">${esc(d.filename)}</span><span class="qdoc-meta">${d.pages} ${esc((d.unit_label || sourceUnitLabel(d.filename)).toLowerCase())}${d.pages === 1 ? "" : "s"}</span></label>`).join("");
  box.addEventListener("change", checkStart);
  checkStart();
}
const chosenDocs = () => Array.from(document.querySelectorAll("#quiz-docs input:checked")).map((i) => +i.value);
const chosenTypes = () => Array.from(document.querySelectorAll("#q-types input:checked")).map((i) => i.value);
function checkStart() { $("quiz-start").disabled = !chosenDocs().length || !chosenTypes().length; }
$("q-types").addEventListener("change", checkStart);

function setError(msg) { const e = $("quiz-error"); e.textContent = msg || ""; e.hidden = !msg; }

async function startQuiz(retryOf = null) {
  setError("");
  const btn = $("quiz-start");
  btn.classList.add("is-loading"); btn.disabled = true;
  settings = { doc_ids: chosenDocs(), count: +$("q-count").value, types: chosenTypes(), timed: $("q-timed").checked };
  try {
    const res = await api("/quiz/start", retryOf ? { retry_of: retryOf, timed: settings.timed } : settings);
    if (res.status === 401) return (location = "/login");
    const data = await res.json();
    if (!res.ok) { show("setup"); return setError(data.error || "Could not start the quiz."); }
    state = { id: data.quiz_id, qs: data.questions, i: 0, score: 0, timed: data.timed };
    show("stage");
    if (data.note) { $("qm-say").textContent = data.note; }
    showQuestion(!!data.note);
  } catch (e) { show("setup"); setError("Could not start the quiz. Please try again."); }
  finally { btn.classList.remove("is-loading"); checkStart(); }
}
$("quiz-start").addEventListener("click", () => startQuiz());

function show(which) {
  $("quiz-setup").hidden = which !== "setup"; $("quiz-stage").hidden = which !== "stage"; $("quiz-result").hidden = which !== "result";
  window.scrollTo({ top: 0, behavior: "smooth" });
}

// ---------------------------------------------------------------- one question
function showQuestion(keepSay) {
  const q = state.qs[state.i], n = state.qs.length;
  state.answered = false;
  $("q-count-label").textContent = `Question ${state.i + 1} of ${n}`;
  $("q-score").textContent = state.score;
  $("q-progress").style.width = `${(state.i / n) * 100}%`;
  if (!keepSay) $("qm-say").textContent = state.i === 0 ? pick(SAY.start) : "Next one. You can do it!";
  const badge = $("q-type"); badge.textContent = q.type_label; badge.className = "qt-badge qt-" + ({ term: "definition", meaning: "definition", blank: "explanation", list: "list", tf: "comparison" }[q.type] || "general");
  $("q-prompt").textContent = q.prompt;
  $("q-options").innerHTML = q.options.map((o, k) =>
    `<button type="button" class="opt" data-i="${k}"><span class="opt-key">${q.type === "tf" ? (k ? "F" : "T") : "ABCD"[k]}</span><span class="opt-text">${esc(o)}</span></button>`).join("");
  $("q-feedback").hidden = true; $("q-next").hidden = true;
  const h = $("q-prompt"); h.classList.remove("pop"); void h.offsetWidth; h.classList.add("pop");
  if (state.timed) startTimer(); else $("q-timer").hidden = true;
}

function startTimer() {
  clearInterval(timer);
  const box = $("q-timer"), bar = $("q-timer-bar"), txt = $("q-timer-text");
  box.hidden = false; box.classList.remove("low");
  const end = Date.now() + SECONDS * 1000;
  const tick = () => {
    const left = Math.max(0, end - Date.now());
    bar.style.width = `${(left / (SECONDS * 1000)) * 100}%`;
    txt.textContent = `${Math.ceil(left / 1000)}s`;
    box.classList.toggle("low", left < 8000);
    if (left <= 0) { clearInterval(timer); answer(-1); }
  };
  tick(); timer = setInterval(tick, 100);
}

$("q-options").addEventListener("click", (e) => { const b = e.target.closest(".opt"); if (b) answer(+b.dataset.i); });

async function answer(choice) {
  if (state.answered) return;
  state.answered = true; clearInterval(timer);
  const opts = document.querySelectorAll("#q-options .opt");
  opts.forEach((o) => (o.disabled = true));
  const q = state.qs[state.i];
  const res = await api(`/quiz/api/${state.id}/answer`, { qid: q.id, choice });
  if (!res.ok) { $("qm-say").textContent = "Something went wrong. Please refresh."; return; }
  const r = await res.json();
  state.score = r.score; $("q-score").textContent = r.score;
  opts.forEach((o) => { const i = +o.dataset.i; if (i === r.answer_index) o.classList.add("correct"); else if (i === r.chosen) o.classList.add("wrong"); });
  $("qm-say").textContent = pick(r.chosen === -1 ? SAY.time : r.correct ? SAY.right : SAY.wrong);
  $("q-verdict").className = "q-verdict " + (r.correct ? "ok" : "bad");
  $("q-verdict").textContent = r.correct ? "✓ Correct" : (r.chosen === -1 ? "⏱ Time's up" : "✗ Not quite") + `. The answer is “${q.options[r.answer_index]}”.`;
  $("q-explain").textContent = r.explain;
  const src = $("q-source");
  src.setAttribute("data-view", JSON.stringify({ doc_id: r.source.doc_id, page: r.source.page, highlights: [r.source.hl], title: r.source.doc_name }));
  const pdfSource = /\.pdf$/i.test(r.source.doc_name);
  src.textContent = pdfSource
    ? `📄 View in the PDF (page ${r.source.page})`
    : `📄 Download source (${sourceUnitLabel(r.source.doc_name)} ${r.source.page})`;
  $("q-feedback").hidden = false;
  const last = state.i === state.qs.length - 1;
  const nx = $("q-next"); nx.textContent = last ? "See my results" : "Next question"; nx.hidden = false; nx.focus({ preventScroll: true });
  $("q-progress").style.width = `${((state.i + 1) / state.qs.length) * 100}%`;
}

$("q-next").addEventListener("click", () => { if (state.i === state.qs.length - 1) finish(); else { state.i++; showQuestion(); } });
document.addEventListener("keydown", (e) => {
  if ($("quiz-stage").hidden || !document.getElementById("viewer").hidden) return;
  if (!state.answered && /^[1-4]$/.test(e.key)) { const b = document.querySelector(`#q-options .opt[data-i="${+e.key - 1}"]`); if (b) answer(+e.key - 1); }
  else if (state.answered && e.key === "Enter" && document.activeElement !== $("q-source")) { e.preventDefault(); $("q-next").click(); }
});

// ---------------------------------------------------------------- result
async function finish() {
  const res = await api(`/quiz/api/${state.id}/finish`);
  const r = await res.json();
  show("result");
  const [, title, msg] = VERDICT.find(([min]) => r.percent >= min);
  $("r-title").textContent = title; $("r-msg").textContent = msg + ` You got ${r.score} of ${r.total} right.`;
  $("r-frac").textContent = `${r.score} / ${r.total}`;
  const ring = $("r-ring"), pc = $("r-percent"); let t0 = null;
  const anim = (ts) => { t0 = t0 || ts; const k = Math.min((ts - t0) / 900, 1), v = Math.round(r.percent * (1 - Math.pow(1 - k, 3)));
    pc.textContent = v + "%"; ring.style.setProperty("--p", v); if (k < 1) requestAnimationFrame(anim); };
  requestAnimationFrame(anim);
  $("r-practice").hidden = r.score === r.total;
  $("r-practice").onclick = () => { state.retry = r.quiz_id; startQuiz(r.quiz_id); };
  $("r-review").innerHTML = r.review.map((q, n) => {
    const right = q.chosen === q.answer_index;
    return `<div class="rv ${right ? "ok" : "bad"}">
      <div class="rv-head"><b>${right ? "✓" : "✗"}</b><span>Question ${n + 1} · ${esc(q.type_label)}</span></div>
      <div class="rv-prompt">${esc(q.prompt)}</div>
      <div class="rv-ans"><span>Correct: <b>${esc(q.options[q.answer_index])}</b></span>${right ? "" : `<span class="your">You: ${q.chosen >= 0 ? esc(q.options[q.chosen]) : "(no answer)"}</span>`}</div>
      <p class="rv-explain">${esc(q.explain)}</p>
      <button type="button" class="src-btn" data-view="${viewAttr({ doc_id: q.source.doc_id, page: q.source.page, highlights: [q.source.hl], title: q.source.doc_name })}">📄 ${/\.pdf$/i.test(q.source.doc_name) ? `Page ${q.source.page}` : `Download source (${sourceUnitLabel(q.source.doc_name)} ${q.source.page})`}</button>
    </div>`; }).join("");
}
$("r-again").addEventListener("click", () => { show("setup"); setError(""); });

loadDocs();
