"use strict";
const byId = id => document.getElementById(id);
let token = "";
let epoch = 0;
let refreshSequence = 0;
const status = message => { byId("status").textContent = message; };
async function api(path, body) {
  const options = {headers: {"Authorization": "Bearer " + token}};
  if (body !== undefined) {
    options.method = "POST";
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Anfrage fehlgeschlagen");
  return data;
}
function clear() {
  for (const kind of ["event", "task", "shopping"]) byId(kind).replaceChildren();
}
function render(items) {
  clear();
  for (const item of items) {
    const row = document.createElement("li");
    if (item.done) row.classList.add("done");
    const text = document.createElement("span");
    text.textContent = item.title;
    const detail = document.createElement("small");
    detail.textContent = [item.date, item.created_by].filter(Boolean).join(" · ");
    text.append(detail);
    row.append(text);
    if (item.kind !== "event") {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = item.done ? "Öffnen" : "Erledigt";
      button.setAttribute("aria-label", button.textContent + ": " + item.title);
      button.addEventListener("click", async () => {
        button.disabled = true;
        const current = epoch;
        try {
          await api("/api/items/" + item.id + "/completion", {done: !item.done});
          if (current === epoch) await refresh();
        } catch (error) {
          if (current === epoch) status(error.message);
        } finally { button.disabled = false; }
      });
      row.append(button);
    }
    byId(item.kind).append(row);
  }
}
async function refresh() {
  const current = epoch;
  const sequence = ++refreshSequence;
  try {
    const data = await api("/api/items");
    if (current === epoch && sequence === refreshSequence) render(data.items);
  } catch (error) {
    if (current === epoch && sequence === refreshSequence) throw error;
  }
}
byId("login-form").addEventListener("submit", async event => {
  event.preventDefault();
  token = byId("token").value;
  byId("token").value = "";
  const current = ++epoch;
  try {
    await refresh();
    if (current !== epoch) return;
    byId("login").hidden = true;
    byId("workspace").hidden = false;
    status("");
  } catch (error) {
    if (current === epoch) { token = ""; clear(); status(error.message); }
  }
});
byId("logout").addEventListener("click", () => {
  epoch++; token = ""; clear(); byId("workspace").hidden = true;
  byId("login").hidden = false; byId("add").reset(); status("");
});
byId("add").addEventListener("submit", async event => {
  event.preventDefault();
  const current = epoch;
  const button = event.currentTarget.querySelector("button");
  button.disabled = true;
  try {
    await api("/api/items", {kind: byId("kind").value, title: byId("title").value, date: byId("date").value || null});
    if (current !== epoch) return;
    byId("title").value = ""; byId("date").value = "";
    status("Gespeichert."); await refresh();
  } catch (error) {
    if (current === epoch) status(error.message);
  } finally { button.disabled = false; }
});
