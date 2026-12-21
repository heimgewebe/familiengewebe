/* Opt-in shared snapshot and bounded mutation queue. No authenticated HTML,
 * credentials, private entries, or general response cache. */
"use strict";
(() => {
    const META = "familiengewebe.offline.v1.session";
    const DATA = "familiengewebe.offline.v1.snapshot";
    const QUEUE = "familiengewebe.offline.v1.queue";
    const MAX_AGE = 24 * 60 * 60 * 1000;
    const MAX_QUEUE = 50;
    const UUID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;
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
        localStorage.removeItem(QUEUE);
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
    function project(raw, editableHeader) {
        const editableIds = new Set((editableHeader || "").split(",").filter(id => UUID.test(id)));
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
        function target(row, id) {
            if (!UUID.test(id) || !Number.isInteger(row.revision) || row.revision < 1 ||
                row.revision >= 2147483647) throw Error("invalid target");
            return {item_id:id, revision:row.revision, title:title(row)};
        }
        const editables = {
            events:group("events", row => editableIds.has(row.event_id) ? target(row, row.event_id) : null),
            tasks:group("tasks", row => target(row, row.id)),
            shopping:group("shopping", row => target(row, row.id))
        };
        return {from:raw.from, to:raw.to_exclusive, events, tasks, shopping, editables,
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
        if (!valid) {
            localStorage.removeItem(DATA);
            if (same(value, meta)) localStorage.removeItem(QUEUE);
            return null;
        }
        return value;
    }
    // Web Locks serialize changes and replay across tabs. On browsers without
    // this capability the existing read-only cache remains available.
    function timeoutSignal() {
        if (typeof AbortSignal.timeout === "function") return AbortSignal.timeout(8000);
        const controller = new AbortController();
        setTimeout(() => controller.abort(), 8000);
        return controller.signal;
    }
    function locked(fn) {
        return navigator.locks ? navigator.locks.request("familiengewebe-offline", fn) : fn();
    }
    function queueFor(value) {
        const queue = read(QUEUE), now = Date.now();
        if (!value || !queue || !same(queue, value) || queue.path !== value.path ||
            !Number.isFinite(queue.enabledAt) || !Number.isFinite(queue.expiresAt) ||
            now < queue.enabledAt || now >= queue.expiresAt ||
            queue.expiresAt > queue.enabledAt + MAX_AGE ||
            !Array.isArray(queue.items) || queue.items.length > MAX_QUEUE ||
            !queue.items.every(item => item && ["pending","conflict","invalid"].includes(item.status) &&
                item.operation && UUID.test(item.operation.operation_id) &&
                (item.targetTitle === undefined || (typeof item.targetTitle === "string" &&
                    Array.from(item.targetTitle).length <= 200)))) return null;
        return queue;
    }
    function storeQueue(value, queue) {
        const fresh = current();
        if (!same(value, fresh) || value.path !== fresh.path ||
            Date.now() >= queue.expiresAt) throw Error("offline context expired");
        const encoded = JSON.stringify(queue);
        if (queue.items.length > MAX_QUEUE || encoded.length > 64 * 1024) throw Error("queue full");
        localStorage.setItem(QUEUE, encoded);
        if (!same(value, read(META))) throw Error("session changed");
    }
    async function queueChange(value, change) {
        if (!navigator.locks) return;
        try {
            await locked(() => {
                const fresh = current();
                if (!same(value, fresh) || value.path !== fresh.path) throw Error("context changed");
                const queue = queueFor(fresh);
                if (!queue) throw Error("queue unavailable");
                change(queue, fresh);
                storeQueue(fresh, queue);
            });
            await refreshView(navigator.onLine);
        } catch (_) { message("Änderung nicht gespeichert. Offline-Kontext oder Warteschlange nicht verfügbar."); }
    }
    function pendingTarget(queue, target) {
        return queue.items.some(item => item.operation.item_id === target.item_id);
    }
    function element(tag, value) {
        const node = document.createElement(tag);
        if (value !== undefined) node.textContent = value;
        return node;
    }
    function button(label, handler) {
        const node = element("button", label);
        node.type = "button";
        node.addEventListener("click", handler);
        return node;
    }
    function field(form, label, name, type, value, maxLength) {
        const wrapper = element("label", label + " ");
        const input = element("input");
        input.name = name;
        input.type = type;
        input.value = value || "";
        if (maxLength) input.maxLength = maxLength;
        wrapper.append(input);
        form.append(wrapper);
        return input;
    }
    function enqueue(value, operation, targetTitle) {
        return queueChange(value, queue => {
            if (operation.item_id && pendingTarget(queue, operation)) throw Error("target pending");
            // The title was already in the shared projection. Keep it with
            // the local entry, never send it as a mutation field.
            queue.items.push({status:"pending", targetTitle,
                operation:{...operation, operation_id:crypto.randomUUID()}});
        });
    }
    function shiftDate(value, days) {
        if (!ISO_DATE.test(value)) return null;
        const date = new Date(value + "T00:00:00Z");
        if (!Number.isFinite(date.getTime()) || date.toISOString().slice(0,10) !== value) return null;
        date.setUTCDate(date.getUTCDate() + days);
        const shifted = date.toISOString().slice(0,10);
        return ISO_DATE.test(shifted) && !shifted.startsWith("0000-") ? shifted : null;
    }
    function createForm(value, kind) {
        const form = element("form");
        form.dataset.offlineCreate = kind;
        const titleInput = field(form, "Titel", "title", "text", "", 200);
        titleInput.required = true;
        if (kind === "event") {
            field(form, "Beginn", "start", "date", value.projection.from).required = true;
            field(form, "Bis (einschließlich, optional)", "end", "date", "");
        } else if (kind === "task") field(form, "Frist", "due", "date", "");
        else field(form, "Menge", "quantity", "text", "", 100);
        const submit = element("button", "Offline hinzufügen");
        submit.type = "submit";
        form.append(submit);
        form.addEventListener("submit", async event => {
            event.preventDefault();
            if (submit.disabled) return;
            const fields = Object.fromEntries(new FormData(form));
            if (!fields.title.trim()) return;
            if (kind === "event") {
                const end = fields.end || fields.start;
                const exclusive = shiftDate(end, 1);
                if (!shiftDate(fields.start, 0) || !exclusive || end < fields.start) {
                    message("Das Enddatum darf nicht vor dem Beginn liegen."); return;
                }
                // Convert only the form boundary; queued/API dates remain exclusive.
                fields.end = exclusive;
            }
            submit.disabled = true;
            try { await enqueue(value, {action:"create", kind, fields}); }
            finally { submit.disabled = false; }
        });
        return form;
    }
    // Only offer the exact update reviewed against a fresh shared snapshot.
    // Never infer success or overwrite a missing, private or truncated target.
    function conflictTarget(value, op) {
        const key = op.action === "rename" && op.kind === "event" ? "events" :
            op.action === "completion" && op.done === true ?
                {task:"tasks", shopping:"shopping"}[op.kind] : null;
        if (!key || !Number.isInteger(op.revision)) return null;
        const targets = value.projection.editables?.[key];
        const index = targets?.findIndex(t => t && t.item_id === op.item_id && t.revision > op.revision);
        if (index === undefined || index < 0) return null;
        return {target:targets[index], label:value.projection[key][index]};
    }
    function offerRetry(row, value, item) {
        const op = item.operation;
        const match = conflictTarget(value, op);
        if (!match) {
            row.append(element("p", "Kein neuer bearbeitbarer Stand verfügbar. Bitte online prüfen."));
            return;
        }
        const {target, label} = match;
        row.append(element("p", "Aktueller Stand: " + label));
        if (op.action === "rename" && op.title === target.title) {
            row.append(element("p", "Der gewünschte Titel ist bereits gespeichert."));
            return;
        }
        const action = op.action === "rename" ? "Meinen Titel übernehmen" : "Jetzt als erledigt markieren";
        row.append(button(action, () => queueChange(value, (queue, fresh) => {
            const entry = queue.items.find(i => i.operation.operation_id === op.operation_id);
            const currentMatch = conflictTarget(fresh, op);
            if (entry?.status !== "conflict" || JSON.stringify(entry.operation) !== JSON.stringify(op) ||
                currentMatch?.target.revision !== target.revision || currentMatch.label !== label)
                throw Error("conflict changed");
            // New consent against a different revision needs its own receipt.
            entry.operation = {...op, operation_id:crypto.randomUUID(), revision:target.revision};
            entry.targetTitle = target.title;
            entry.status = "pending";
        })));
    }
    function renderQueue(value, queue, verified) {
        const panel = element("section");
        panel.className = "panel";
        panel.append(element("h2", "Offline-Änderungen"));
        if (!navigator.locks) {
            panel.append(element("p", "Dieser Browser unterstützt nur die Lesekopie."));
        } else if (!queue) {
            panel.append(element("p", "Nur gemeinsame Daten. Ausstehende Änderungen sind lokal und verfallen spätestens mit der 24-Stunden-Frist. Konflikte werden nicht automatisch überschrieben."));
            panel.append(button("Offline-Bearbeitung aktivieren", async () => {
                try {
                    await locked(() => {
                        const fresh = current();
                        if (!same(value, fresh) || fresh.path !== value.path) throw Error("context changed");
                        if (!queueFor(fresh)) storeQueue(fresh, {binding:fresh.binding, epoch:fresh.epoch, path:fresh.path,
                            enabledAt:Date.now(), expiresAt:fresh.savedAt + MAX_AGE, items:[]});
                    });
                    render(current());
                } catch (_) { message("Offline-Bearbeitung nicht verfügbar."); }
            }));
        } else {
            const deadline = new Intl.DateTimeFormat("de-DE", {
                dateStyle:"short", timeStyle:"short", timeZone:"Europe/Berlin"
            }).format(new Date(queue.expiresAt));
            const expiry = element("p", queue.items.length + " ausstehende oder zu klärende Änderungen. " +
                "Nicht synchronisierte Änderungen verfallen am " + deadline + " (Berlin).");
            expiry.id = "offline-queue-expiry";
            expiry.dataset.expiresAt = String(queue.expiresAt);
            panel.append(expiry);
            const list = element("ul");
            list.id = "offline-queue";
            for (const item of queue.items) {
                const op = item.operation;
                const description = op.fields?.title ||
                    (op.action === "rename" && item.targetTitle ? item.targetTitle + " → " + op.title : null) ||
                    item.targetTitle || op.title ||
                    (typeof op.item_id === "string" ? op.item_id.slice(0,8) : "");
                const category = {event:"Termin", task:"Aufgabe", shopping:"Einkauf"}[op.kind] || "Eintrag";
                const action = {create:"anlegen", completion:op.done ? "erledigen" : "öffnen", rename:"umbenennen"}[op.action] || "ändern";
                const label = {pending:"Ausstehend", conflict:"Konflikt – aktuellen Stand prüfen", invalid:"Ungültig"}[item.status];
                const row = element("li", label + " · " + category + " " + action + " · " + description + " ");
                if (verified && item.status === "conflict") offerRetry(row, value, item);
                row.append(button("Verwerfen", () => queueChange(value, q => {
                    q.items = q.items.filter(entry => entry.operation.operation_id !== op.operation_id);
                })));
                list.append(row);
            }
            panel.append(list);
        }
        content.append(panel);
    }
    async function replay(value) {
        let queue = queueFor(value);
        if (!queue || !queue.items.some(i => i.status === "pending")) return {kind:"ok"};
        const path = value.path.slice(0, -"snapshot/".length) + "offline-sync/";
        const headers = {Accept:"application/json", "X-Familiengewebe-Offline-Binding":value.binding};
        const options = () => ({credentials:"same-origin", cache:"no-store", redirect:"manual",
            signal:timeoutSignal()});
        function denied(response) {
            return response.type === "opaqueredirect" || response.status === 401 ||
                response.status === 403 || (response.ok &&
                response.headers.get("X-Familiengewebe-Offline-Binding") !== value.binding);
        }
        let bootstrap;
        try { bootstrap = await fetch(path, {...options(), headers}); }
        catch (_) { return {kind:"network"}; }
        if (!same(value, current())) return {kind:"changed"};
        if (denied(bootstrap) || bootstrap.status === 404) {
            remove(); return {kind:"denied"};
        }
        if (!bootstrap.ok) return {kind:"error"};
        let token;
        try {
            const json = await bootstrap.json();
            if (json.schema_version !== 1 || typeof json.csrf !== "string" ||
                !/^[a-zA-Z0-9]{64}$/.test(json.csrf)) return {kind:"error"};
            token = json.csrf;
        } catch (_) { return {kind:"error"}; }
        for (const item of queue.items.slice()) {
            const fresh = current();
            queue = queueFor(fresh);
            if (!same(value, fresh) || !queue || queue.path !== value.path) return {kind:"changed"};
            if (item.status !== "pending") continue;
            const operation = item.operation;
            let response;
            try {
                response = await fetch(path, {...options(), method:"POST",
                    headers:{...headers, "Content-Type":"application/json", "X-CSRFToken":token},
                    body:JSON.stringify(operation)});
            } catch (_) { return {kind:"network"}; }
            if (!same(value, current()) || !queueFor(current())) return {kind:"changed"};
            if (denied(response)) { remove(); return {kind:"denied"}; }
            if ([400,404,409].includes(response.status)) {
                item.status = response.status === 400 ? "invalid" : "conflict";
                queue.items = queue.items.map(entry =>
                    entry.operation.operation_id === operation.operation_id ? item : entry);
            } else if (response.ok) {
                let ack;
                try { ack = await response.json(); } catch (_) { return {kind:"error"}; }
                if (ack.schema_version !== 1 || ack.operation_id !== operation.operation_id ||
                    !UUID.test(ack.item_id)) return {kind:"error"};
                queue.items = queue.items.filter(entry => entry.operation.operation_id !== operation.operation_id);
            } else return {kind:"error"};
            storeQueue(value, queue);
        }
        return {kind:"ok"};
    }
    function render(value, detail, verified = false) {
        if (!content) return;
        clearTimeout(timer);
        content.replaceChildren();
        content.hidden = !value;
        if (!value) { message(detail || "Keine gültigen Offline-Daten gespeichert."); return; }
        const stamp = new Intl.DateTimeFormat("de-DE", {dateStyle:"short",timeStyle:"short",
            timeZone:"Europe/Berlin"}).format(new Date(value.savedAt));
        const projection = value.projection;
        const queue = queueFor(value);
        if (!queue && read(QUEUE)) {
            // Purge expired/mismatched data under the same cross-tab lock.
            locked(() => {
                if (!queueFor(current())) localStorage.removeItem(QUEUE);
            }).catch(() => message("Abgelaufene Offline-Änderungen konnten nicht gelöscht werden."));
        }
        message("Stand: " + stamp + " · Zeitraum " + projection.from + " bis " + (shiftDate(projection.to, -1) || projection.to) +
            ". " + (projection.incomplete ? "Unvollständige Daten. " : "") +
            (detail || "Lokale Lesekopie, keine Live-Daten."));
        renderQueue(value, queue, verified);
        for (const [key,label] of [["events","Termine"],["tasks","Aufgaben"],["shopping","Einkauf"]]) {
            const section = document.createElement("section");
            section.className = "panel";
            const heading = document.createElement("h2");
            heading.textContent = label;
            section.append(heading);
            const list = document.createElement("ul");
            for (const [index,text] of (projection[key].length ? projection[key] : ["Keine Einträge"]).entries()) {
                const item = element("li", text + " ");
                const target = projection.editables?.[key]?.[index];
                if (queue && target && UUID.test(target.item_id) &&
                    Number.isInteger(target.revision) && !pendingTarget(queue, target)) {
                    const kind = {events:"event",tasks:"task",shopping:"shopping"}[key];
                    const identity = {kind, item_id:target.item_id, revision:target.revision};
                    if (kind === "event") {
                        const form = element("form");
                        const name = field(form, "Serientitel", "title", "text", target.title, 200);
                        name.required = true;
                        const submit = element("button", "Offline umbenennen");
                        submit.type = "submit"; form.append(submit);
                        form.addEventListener("submit", event => {
                            event.preventDefault();
                            if (name.value.trim()) enqueue(value, {...identity, action:"rename", title:name.value}, target.title);
                        });
                        item.append(form);
                    } else item.append(button("Offline erledigen", () =>
                        enqueue(value, {...identity, action:"completion", done:true}, target.title)));
                }
                list.append(item);
            }
            section.append(list);
            if (queue) section.append(createForm(value, {events:"event",tasks:"task",shopping:"shopping"}[key]));
            content.append(section);
        }
        const expiry = Math.min(value.savedAt + MAX_AGE, queue ? queue.expiresAt : Infinity);
        timer = setTimeout(() => refreshView(false), Math.max(0, expiry - Date.now()));
    }
    async function fetchSnapshot(path, meta) {
        if (!SNAPSHOT.test(path) || !meta || !BINDING.test(meta.binding)) throw Error("invalid request");
        let response;
        try {
            response = await fetch(path + "?days=7", {credentials:"same-origin", cache:"no-store",
                redirect:"manual", signal:timeoutSignal(), headers:{Accept:"application/json"}});
        } catch (_) { return {kind:"network"}; }
        if (response.type === "opaqueredirect" || response.status === 401 ||
            response.status === 403 || response.status === 404 ||
            (response.ok && response.headers.get("X-Familiengewebe-Offline-Binding") !== meta.binding))
            return {kind:"denied"};
        if (!response.ok) return {kind:"error"};
        const raw = await response.text();
        if (raw.length > 512 * 1024) return {kind:"error"};
        try { return {kind:"ok", projection:project(JSON.parse(raw), response.headers.get("X-Familiengewebe-Offline-Editable"))}; }
        catch (_) { return {kind:"error"}; }
    }
    async function save(path, meta) {
        const previous = current(), queue = queueFor(previous);
        if (!queue && read(QUEUE)) localStorage.removeItem(QUEUE);
        if (queue && queue.path !== path && queue.items.length) return {kind:"queue_pending"};
        const result = await fetchSnapshot(path, meta);
        if (!same(meta, read(META))) return {kind:"changed"};
        if (result.kind === "denied") { remove(); return result; }
        if (result.kind === "ok") {
            if (previous && previous.path !== path) localStorage.removeItem(QUEUE);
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
            const result = await locked(async () => {
                const fresh = current();
                if (!same(value, fresh) || fresh.path !== value.path) return {kind:"changed"};
                const replayed = navigator.locks ? await replay(fresh) : {kind:"ok"};
                if (replayed.kind !== "ok") return replayed;
                return save(fresh.path, {binding:fresh.binding, epoch:fresh.epoch});
            });
            if (result.kind === "ok") {
                const latest = current();
                if (same(latest, result.value) && latest.path === result.value.path &&
                    latest.savedAt === result.value.savedAt) render(latest, "Verbindung geprüft.", true);
                else render(latest);
            }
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
                    const result = await locked(() => save(saveButton.dataset.snapshot, meta));
                    message(result.kind === "ok" ? "Gemeinsame Daten für höchstens 24 Stunden gespeichert." :
                        result.kind === "denied" || result.kind === "changed" ?
                        "Sitzung oder Berechtigung geändert; bitte neu anmelden." : result.kind === "queue_pending" ?
                        "Ausstehende Änderungen im bisherigen Haushalt zuerst synchronisieren oder verwerfen." : "Speichern fehlgeschlagen.");
                } catch (_) { message("Offline-Speicherung nicht verfügbar."); }
                finally { saveButton.disabled = false; }
            });
        } catch (_) { message("Offline-Speicher nicht verfügbar."); }
        async function syncOnlineQueue() {
            if (!navigator.locks || !navigator.onLine) return;
            try {
                await locked(async () => {
                    const value = current(), queue = queueFor(value);
                    if (!queue && read(QUEUE)) localStorage.removeItem(QUEUE);
                    if (!value || value.binding !== binding || !queue?.items.length) return;
                    const result = await replay(value);
                    if (result.kind === "ok") {
                        await save(value.path, {binding:value.binding,epoch:value.epoch});
                        const queue = queueFor(current());
                        message(queue?.items.length ? "Offline-Änderungen prüfen: ausstehende Änderungen oder Konflikte." :
                            "Offline-Änderungen synchronisiert. Bitte Ansicht aktualisieren.");
                    }
                });
            } catch (_) { message("Offline-Synchronisation nicht verfügbar."); }
        }
        window.addEventListener("online", syncOnlineQueue);
        syncOnlineQueue();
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
            if (event.key === META || event.key === DATA || event.key === QUEUE || event.key === null) refreshView(false);
        });
        document.addEventListener("visibilitychange", () => {
            if (!document.hidden) refreshView(true);
        });
        window.addEventListener("pageshow", event => { if (event.persisted) refreshView(true); });
        refreshView(true);
    } else setupOnline();
})();
