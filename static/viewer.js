// PDF viewer modal: shows one rendered page with the answer highlighted.
// Open it from anywhere with  Viewer.open({doc_id, page, highlights:[...], title})
// or by clicking any element that carries  data-view='{"doc_id":1,"page":2,"highlights":["..."],"title":"x.pdf"}'
const Viewer = (() => {
  const $ = (id) => document.getElementById(id);
  const root = $("viewer");
  if (!root) return { open() {} };
  const csrf = () => (document.querySelector('meta[name="csrf-token"]') || {}).content || "";
  const ZOOMS = [1.0, 1.5, 2.0, 2.5];
  let st = { docId: null, page: 1, total: 1, hl: [], zoom: 1, title: "" };
  let url = null, token = 0;

  async function load() {
    const my = ++token;
    $("v-loading").hidden = false; $("v-loading").textContent = "Loading page…"; $("v-img").style.opacity = ".35";
    $("v-loading").prepend(Object.assign(document.createElement("span"), { className: "spinner" }));
    try {
      const res = await fetch("/page_image", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf() },
        body: JSON.stringify({ doc_id: st.docId, page: st.page, highlights: st.hl, scale: ZOOMS[st.zoom] }),
      });
      if (my !== token) return;
      if (!res.ok) {
        let msg = "Could not load this page."; try { msg = (await res.json()).error || msg; } catch (e) {}
        $("v-loading").textContent = msg; return;
      }
      st.total = +res.headers.get("X-Page-Count") || 1;
      st.page = +res.headers.get("X-Page") || st.page;
      const hits = +res.headers.get("X-Highlights") || 0;
      const blob = await res.blob();
      if (url) URL.revokeObjectURL(url);
      url = URL.createObjectURL(blob);
      $("v-img").src = url; $("v-img").style.opacity = "1"; $("v-loading").hidden = true;
      $("v-page").textContent = `${st.page} / ${st.total}`;
      $("v-prev").disabled = st.page <= 1; $("v-next").disabled = st.page >= st.total;
      $("v-note").textContent = st.hl.length ? (hits ? "✔ answer highlighted on this page" : "no highlight on this page") : "";
    } catch (err) {
      if (my === token) $("v-loading").textContent = "Could not load this page.";
    }
  }

  function open(opts) {
    if (!/\.pdf$/i.test(opts.title || "")) {
      window.location.assign(`/documents/${opts.doc_id}/download`);
      return;
    }
    st = { docId: opts.doc_id, page: opts.page || 1, total: 1, hl: (opts.highlights || []).filter(Boolean), zoom: 1, title: opts.title || "Document" };
    $("v-title").textContent = st.title;
    root.hidden = false; document.body.classList.add("no-scroll");
    $("viewer").querySelector(".viewer-body").scrollTop = 0;
    load();
  }
  function close() { root.hidden = true; document.body.classList.remove("no-scroll"); token++; if (url) { URL.revokeObjectURL(url); url = null; } $("v-img").removeAttribute("src"); }
  function go(delta) { const p = st.page + delta; if (p >= 1 && p <= st.total) { st.page = p; $("viewer").querySelector(".viewer-body").scrollTop = 0; load(); } }
  function zoom(delta) { const z = Math.max(0, Math.min(ZOOMS.length - 1, st.zoom + delta)); if (z !== st.zoom) { st.zoom = z; load(); } }

  $("v-prev").onclick = () => go(-1); $("v-next").onclick = () => go(1);
  $("v-in").onclick = () => zoom(1);  $("v-out").onclick = () => zoom(-1);
  root.addEventListener("click", (e) => { if (e.target.closest("[data-close]")) close(); });
  document.addEventListener("keydown", (e) => {
    if (root.hidden) return;
    if (e.key === "Escape") close(); else if (e.key === "ArrowRight") go(1); else if (e.key === "ArrowLeft") go(-1);
  });
  // any element with data-view opens the viewer
  document.addEventListener("click", (e) => {
    const el = e.target.closest("[data-view]");
    if (!el) return;
    e.preventDefault();
    try { open(JSON.parse(el.getAttribute("data-view"))); } catch (err) { console.error(err); }
  });
  return { open, close };
})();
