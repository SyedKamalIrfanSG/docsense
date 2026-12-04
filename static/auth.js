// Login / register / forgot-password pages: Show/Hide password + loading state on submit.
document.querySelectorAll(".pw-toggle").forEach((btn) => {
  btn.addEventListener("click", () => {
    const input = btn.parentElement.querySelector("input");
    const show = input.type === "password";
    input.type = show ? "text" : "password";
    btn.textContent = show ? "Hide" : "Show";
    btn.setAttribute("aria-label", show ? "Hide password" : "Show password");
  });
});

document.querySelectorAll("form[data-loading]").forEach((form) => {
  form.addEventListener("submit", () => {
    const btn = form.querySelector("button[type=submit]");
    if (btn && form.checkValidity()) {
      btn.classList.add("is-loading");
      setTimeout(() => (btn.disabled = true), 0);     // stop double-clicks, the form still submits
    }
  });
});
// coming back with the browser Back button must not leave the button stuck
window.addEventListener("pageshow", () => {
  document.querySelectorAll(".btn-main.is-loading").forEach((b) => { b.classList.remove("is-loading"); b.disabled = false; });
});
