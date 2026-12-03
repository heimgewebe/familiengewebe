/* Read-only, opt-in shared snapshot. No authenticated HTML, credentials,
 * personal entries, offline writes, or general response cache. */
"use strict";
(() => {
    const META = "familiengewebe.offline.v1.session";
    const DATA = "familiengewebe.offline.v1.snapshot";
    const MAX_AGE = 24 * 60 * 60 * 1000;
    const BINDING = /^[0-9a-f]{64}$/;
    const SNAPSHOT = /^\/api\/v1\/h\/[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\/snapshot\/$/;
    const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;
    const status = document.getElementById("offline-status");
    const content = document.getElementById("offline-content");
    const offline = document.body.hasAttribute("data-offline-page");
    let timer;
    function message(value) { if (status) status.textContent = value; }
    function read(key) {
        try { return JSON.parse(localStorage.getItem(key)); }
        catch (_) { return null; }
    }
    function remove() {
        // Changing the epoch first makes a late in-flight write unusable,
        // even if another tab had already passed its pre-write check.
        localStorage.setItem(META, JSON.stringify({binding:"", epoch:crypto.randomUUID()}));
        localStorage.removeItem(DATA);
    }
    function same(left, right) {
        return !!left && !!right && left.binding === right.binding && left.epoch === right.epoch;
    }
    function sync(binding) {
        const previous = read(META);
        if (!BINDING.test(binding)) {
            if (previous || read(DATA)) remove();
            return null;
        }
        if (previous && previous.binding === binding && typeof previous.epoch === "string")
            return previous;
        remove();
        const value = {binding, epoch:crypto.randomUUID()};
        localStorage.setItem(META, JSON.stringify(value));
        return value;
    }
    function title(row) {
        if (!row || typeof row.title !== "string" || Array.from(row.title).length > 200)
            throw Error("invalid title");
        return row.title;
    }
    function project(raw) {
        if (!raw || raw.schema_version !== 1 || raw.display_zone !== "Europe/Berlin" ||
            !ISO_DATE.test(raw.from) || !ISO_DATE.test(raw.to_exclusive))
            throw Error("invalid snapshot");
        const format = new Intl.DateTimeFormat("de-DE", {
            timeZone:"Europe/Berlin", day:"2-digit", month:"2-digit",
            hour:"2-digit", minute:"2-digit", hourCycle:"h23"
        });
        function group(key, map) {
            const value = raw[key];
            if (!value || !Array.isArray(value.items) || value.items.length > 50 ||
                typeof value.truncated !== "boolean") throw Error("invalid group");
            return value.items.map(map);
        }
        const events = group("events", row => {
            if (typeof row.all_day !== "boolean" || !ISO_DATE.test(row.start))
                throw Error("invalid event");
            const date = row.all_day ? row.start : format.format(new Date(row.start_at));
            return date + " · " + title(row);
        });
        const tasks = group("tasks", row => title(row) +
            (ISO_DATE.test(row.due || "") ? " · " + row.due : ""));
        const shopping = group("shopping", row => {
            if (typeof row.quantity !== "string" || Array.from(row.quantity).length > 100)
                throw Error("invalid quantity");
            return title(row) + (row.quantity ? " · " + row.quantity : "");
        });
        return {from:raw.from, to:raw.to_exclusive, events, tasks, shopping,
            incomplete:["events","tasks","shopping"].some(key => raw[key].truncated) ||
                raw.events.invalid_count > 0};
    }
    function current() {
        const value = read(DATA), meta = read(META);
        if (!value) return null;
        const age = Date.now() - value.savedAt;
        const valid = same(value, meta) && BINDING.test(value.binding) &&
            SNAPSHOT.test(value.path) && Number.isFinite(age) && age >= 0 && age < MAX_AGE &&
            value.projection && ISO_DATE.test(value.projection.from) &&
            ISO_DATE.test(value.projection.to) &&
            ["events","tasks","shopping"].every(k => Array.isArray(value.projection[k]) &&
                value.projection[k].length <= 50 &&
                value.projection[k].every(s => typeof s === "string" && s.length <= 640));
        if (!valid) { localStorage.removeItem(DATA); return null; }
        return value;
    }
    function render(value, detail) {
        if (!content) return;
        clearTimeout(timer);
        content.replaceChildren();
        content.hidden = !value;
        if (!value) { message(detail || "Keine gültigen Offline-Daten gespeichert."); return; }
        const stamp = new Intl.DateTimeFormat("de-DE", {dateStyle:"short",timeStyle:"short",
            timeZone:"Europe/Berlin"}).format(new Date(value.savedAt));
        const projection = value.projection;
        message("Stand: " + stamp + " · Zeitraum " + projection.from + " bis " + projection.to +
            " (exklusiv). " + (projection.incomplete ? "Unvollständige Daten. " : "") +
            (detail || "Lokale Lesekopie, keine Live-Daten."));
        for (const [key,label] of [["events","Termine"],["tasks","Aufgaben"],["shopping","Einkauf"]]) {
            const section = document.createElement("section");
            section.className = "panel";
            const heading = document.createElement("h2");
            heading.textContent = label;
            section.append(heading);
            const list = document.createElement("ul");
            for (const text of projection[key].length ? projection[key] : ["Keine Einträge"]) {
                const item = document.createElement("li");
                item.textContent = text;
                list.append(item);
            }
            section.append(list); content.append(section);
        }
        timer = setTimeout(() => refreshView(false), Math.max(0, MAX_AGE - (Date.now() - value.savedAt)));
    }
    async function fetchSnapshot(path, meta) {
        if (!SNAPSHOT.test(path) || !meta || !BINDING.test(meta.binding)) throw Error("invalid request");
        let response;
        try {
            response = await fetch(path + "?days=7", {credentials:"same-origin", cache:"no-store",
                redirect:"manual", headers:{Accept:"application/json"}});
        } catch (_) { return {kind:"network"}; }
        if (response.type === "opaqueredirect" || response.status === 401 ||
            response.status === 403 || response.status === 404 ||
            (response.ok && response.headers.get("X-Familiengewebe-Offline-Binding") !== meta.binding))
            return {kind:"denied"};
        if (!response.ok) return {kind:"error"};
        const raw = await response.text();
        if (raw.length > 512 * 1024) return {kind:"error"};
        try { return {kind:"ok", projection:project(JSON.parse(raw))}; }
        catch (_) { return {kind:"error"}; }
    }
    async function save(path, meta) {
        const result = await fetchSnapshot(path, meta);
        if (!same(meta, read(META))) return {kind:"changed"};
        if (result.kind === "denied") { remove(); return result; }
        if (result.kind === "ok") {
            const value = {...meta, path, savedAt:Date.now(), projection:result.projection};
            localStorage.setItem(DATA, JSON.stringify(value));
            if (!same(meta, read(META))) return {kind:"changed"};
            return {kind:"ok", value};
        }
        return result;
    }
    async function refreshView(check = true) {
        try {
            let value = current();
            if (!value) { render(null); return; }
            if (!check || !navigator.onLine) { render(value); return; }
            render(null, "Verbindung und Berechtigung werden geprüft.");
            const result = await save(value.path, {binding:value.binding, epoch:value.epoch});
            if (result.kind === "ok") render(current(), "Verbindung geprüft.");
            else if (result.kind === "denied" || result.kind === "changed")
                render(null, "Geräte-Datenstand entfernt: Sitzung oder Berechtigung geändert.");
            else if (result.kind === "network") render(current(), "Keine Verbindung; lokale Lesekopie.");
            else render(null, "Serverantwort nicht nutzbar. Lokale Daten bleiben bis zum Ablauf gespeichert.");
        } catch (_) { render(null, "Offline-Speicher nicht verfügbar."); }
    }
    function setupOnline() {
        const binding = document.body.dataset.offlineBinding || "";
        const saveButton = document.getElementById("offline-save");
        const clearButton = document.getElementById("offline-delete");
        document.addEventListener("submit", event => {
            if (event.target.matches("form[data-offline-logout]")) {
                try { remove(); } catch (_) {}
            }
        }, true);
        try {
            sync(binding);
            if (clearButton) clearButton.addEventListener("click", () => {
                try { remove(); sync(binding); message("Lokale Lesekopie entfernt."); }
                catch (_) { message("Lokale Daten konnten nicht entfernt werden."); }
            });
            if (saveButton) saveButton.addEventListener("click", async () => {
                saveButton.disabled = true;
                try {
                    const registration = await navigator.serviceWorker.ready;
                    if (!registration.active) throw Error("offline shell unavailable");
                    const meta = read(META);
                    if (!meta || meta.binding !== binding) throw Error("session changed");
                    const result = await save(saveButton.dataset.snapshot, meta);
                    message(result.kind === "ok" ? "Gemeinsame Daten für höchstens 24 Stunden gespeichert." :
                        result.kind === "denied" || result.kind === "changed" ?
                        "Sitzung oder Berechtigung geändert; bitte neu anmelden." : "Speichern fehlgeschlagen.");
                } catch (_) { message("Offline-Speicherung nicht verfügbar."); }
                finally { saveButton.disabled = false; }
            });
        } catch (_) { message("Offline-Speicher nicht verfügbar."); }
        if ("serviceWorker" in navigator && window.isSecureContext) {
            navigator.serviceWorker.register("/service-worker.js").then(async () => {
                await navigator.serviceWorker.ready;
                if (saveButton) saveButton.disabled = false;
            }).catch(() => message("Offline-Hülle konnte nicht eingerichtet werden."));
        }
        window.addEventListener("pageshow", event => {
            if (event.persisted) {
                try {
                    const meta = read(META);
                    if (!meta || meta.binding !== binding) location.reload();
                } catch (_) {}
            }
        });
    }
    if (offline) {
        document.getElementById("offline-delete").addEventListener("click", () => {
            try { remove(); render(null, "Lokale Daten gelöscht."); }
            catch (_) { render(null, "Lokaler Speicher nicht verfügbar."); }
        });
        document.getElementById("offline-refresh").addEventListener("click", () => refreshView(true));
        window.addEventListener("online", () => refreshView(true));
        window.addEventListener("storage", event => {
            if (event.key === META || event.key === DATA || event.key === null) refreshView(false);
        });
        document.addEventListener("visibilitychange", () => {
            if (!document.hidden) refreshView(true);
        });
        window.addEventListener("pageshow", event => { if (event.persisted) refreshView(true); });
        refreshView(true);
    } else setupOnline();
})();
