// Progressive enhancement: list actions without losing the scroll position.
// The same forms work without this script. Nothing is stored or cached here.
(() => {
  "use strict";
  // A page answered directly to a form error cannot be reloaded safely.
  if (!document.querySelector("[data-live]") || location.pathname.includes("/add/")) return;
  const status = document.createElement("p");
  status.className = "visually-hidden";
  status.setAttribute("role", "status");
  document.querySelector("main").append(status);
  // One request at a time: responses then arrive in the order of the taps.
  let queue = Promise.resolve();
  let waiting = 0;
  let failed = false;

  function swap(page) {
    const open = new Set([...document.querySelectorAll("[data-live] details[open][id]")].map(el => el.id));
    for (const old of document.querySelectorAll("[data-live]")) {
      const fresh = page.querySelector('[data-live="' + old.dataset.live + '"]');
      if (fresh) old.replaceWith(document.adoptNode(fresh));
    }
    for (const id of open) document.getElementById(id)?.setAttribute("open", "");
    document.dispatchEvent(new Event("planner:updated"));
  }
  function focusNear(list, index) {
    // The used button is gone. Keep keyboard users at the same place.
    const buttons = document.querySelectorAll('[data-live="' + list + '"] .check-button');
    buttons[Math.min(index, buttons.length - 1)]?.focus({preventScroll:true});
  }
  async function send(job) {
    if (failed) return;
    let page, response;
    try {
      response = await fetch(job.url, {method:"POST", body:job.body, credentials:"same-origin", cache:"no-store"});
      if (response.ok) page = new DOMParser().parseFromString(await response.text(), "text/html");
    } catch (_) { /* handled below like any unusable answer */ }
    waiting -= 1;
    if (!page?.querySelector('[data-live="' + job.list + '"]')) {
      // Signed out, offline or rejected: show the regular page instead of guessing.
      failed = true;
      if (response?.ok && response.redirected) location.assign(response.url);
      else location.reload();
      return;
    }
    const notice = page.querySelector('[data-live="notice"] .notice');
    // With further taps waiting, their answer brings the complete newer state.
    if (waiting && !notice) return;
    const refocus = document.activeElement === document.body || job.row.contains(document.activeElement);
    swap(page);
    if (refocus) focusNear(job.list, job.index);
    if (notice) document.querySelector('[data-live="notice"]').scrollIntoView({block:"center"});
    else status.textContent = job.done;
  }
  document.addEventListener("submit", event => {
    const form = event.target;
    const region = form.closest("[data-live]");
    if (event.defaultPrevented || !region || !form.matches("form[data-live-form]")) return;
    event.preventDefault();
    // form.action would name the claim button, not the address.
    const row = form.closest(".item");
    if (row.hasAttribute("data-live-busy")) return;
    const body = new URLSearchParams(new FormData(form));
    if (event.submitter?.name) body.set(event.submitter.name, event.submitter.value);
    const index = [...region.querySelectorAll(".item")].indexOf(row);
    row.setAttribute("data-live-busy", "");
    waiting += 1;
    const job = {url:form.getAttribute("action"), body, row, index, list:region.dataset.live, done:"Liste aktualisiert."};
    queue = queue.then(() => send(job));
  });
})();
