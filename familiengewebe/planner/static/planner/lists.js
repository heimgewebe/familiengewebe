// Progressive enhancement: list actions without losing the scroll position, and
// a current view after returning to the app. The same forms and links work
// without this script. Nothing is stored or cached here.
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
  let background; // the running refresh, dropped as soon as someone taps
  let current = () => {}; // set below on pages that show how old they are

  const markup = element => element.outerHTML.replace(/(name="csrfmiddlewaretoken" value=")[^"]*/g, "$1");
  const shown = new Map([...document.querySelectorAll("[data-live]")].map(el => [el.dataset.live, markup(el)]));
  function swap(page, quiet = false) {
    const open = new Set([...document.querySelectorAll("[data-live] details[open][id]")].map(el => el.id));
    const focus = document.activeElement?.closest("[data-live]") && document.activeElement.getAttribute("aria-label");
    let changed = false;
    for (const old of document.querySelectorAll("[data-live]")) {
      const name = old.dataset.live;
      const fresh = page.querySelector('[data-live="' + name + '"]');
      // A message about the last action stays until the next action.
      if (!fresh || (quiet && name === "notice")) continue;
      // Every answer masks the form token differently; that is not a change.
      const source = markup(fresh);
      if (quiet && shown.get(name) === source) continue;
      shown.set(name, source);
      old.replaceWith(document.adoptNode(fresh));
      changed = true;
    }
    if (!changed) return;
    for (const id of open) document.getElementById(id)?.setAttribute("open", "");
    if (quiet && focus) document.querySelector('[data-live] [aria-label="' + CSS.escape(focus) + '"]')?.focus({preventScroll:true});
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
    current();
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
    background?.abort();
    const job = {url:form.getAttribute("action"), body, row, index, list:region.dataset.live, done:"Liste aktualisiert."};
    queue = queue.then(() => send(job));
  });

  // Another device may have changed the data. Look when the person returns, on
  // request, and once a minute while the page is actually visible. Never hidden.
  const link = document.querySelector("[data-refresh]");
  if (!link) return;
  const EVERY = 60000, RETRY = 5000, LIMIT = 10000;
  const label = link.parentElement.querySelector("[data-stand]");
  const stale = document.createElement("p");
  stale.className = "notice";
  stale.setAttribute("role", "status");
  stale.hidden = true;
  document.querySelector('[data-live="notice"]').after(stale);
  let stand = Date.now(), misses = 0, timer, running = false;
  const clock = () => new Date(stand).toLocaleTimeString("de-DE", {hour:"2-digit", minute:"2-digit"});

  function schedule() {
    clearTimeout(timer);
    if (!document.hidden && !failed) timer = setTimeout(refresh, misses ? Math.min(EVERY, RETRY * 2 ** (misses - 1)) : EVERY);
  }
  current = () => {
    stand = Date.now();
    misses = 0;
    stale.hidden = true;
    if (label) label.textContent = "Stand " + clock() + " Uhr";
    schedule();
  };
  async function load(manual) {
    if (failed || waiting) return;
    let response, page;
    background = new AbortController();
    const limit = setTimeout(() => background.abort(), LIMIT);
    try {
      response = await fetch(location.href, {credentials:"same-origin", cache:"no-store", signal:background.signal});
      if (response.ok) page = new DOMParser().parseFromString(await response.text(), "text/html");
    } catch (_) {
      // No connection, or it broke off halfway: keep the page and say how old it is.
      response = undefined;
    }
    clearTimeout(limit);
    // A tap made meanwhile is waiting. Its answer is newer than this one.
    if (waiting) return;
    if (page?.body.dataset.offlineBinding === document.body.dataset.offlineBinding && !response.redirected) {
      swap(page, true);
      current();
      if (manual) status.textContent = "Ansicht aktualisiert.";
    } else if (page || (response && response.status < 500)) {
      // Signed out, other account or no access: never keep showing the old data.
      failed = true;
      location.reload();
    } else {
      stale.textContent = "Keine Verbindung. Du siehst den Stand von " + clock() + " Uhr.";
      stale.hidden = false;
      if (manual) stale.scrollIntoView({block:"center"});
      misses += 1;
    }
  }
  function refresh(manual = false) {
    if (running) return;
    running = true;
    clearTimeout(timer);
    queue = queue.then(() => load(manual)).finally(() => { running = false; schedule(); });
  }
  const returned = () => {
    if (document.hidden) clearTimeout(timer);
    else refresh();
  };
  link.addEventListener("click", event => { event.preventDefault(); refresh(true); });
  document.addEventListener("visibilitychange", returned);
  window.addEventListener("pageshow", event => { if (event.persisted) returned(); });
  window.addEventListener("online", returned);
  current();
})();
