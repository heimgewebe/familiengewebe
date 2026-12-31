(() => {
  const root = document.querySelector("[data-chat-root]");
  const clearAllDrafts = () => {
    try {
      for (let i = sessionStorage.length - 1; i >= 0; i -= 1) {
        const key = sessionStorage.key(i);
        if (key && key.startsWith("fg_chat_draft_")) sessionStorage.removeItem(key);
      }
    } catch (_) { /* ignore storage restrictions */ }
  };
  document.querySelectorAll("form[data-offline-logout]").forEach((f) => {
    f.addEventListener("submit", clearAllDrafts);
  });
  if (!root) return;

  const householdId = root.dataset.householdId || "default";
  const chatDraftKey = `fg_chat_draft_msg_${householdId}`;
  const butlerDraftKey = `fg_chat_draft_butler_${householdId}`;

  const log = root.querySelector("[data-chat-log]");
  const chatForm = root.querySelector("[data-chat-form]");
  const chatBody = chatForm ? chatForm.querySelector('textarea[name="body"]') : null;
  const chatReqInput = chatForm ? chatForm.querySelector("[data-chat-request-id]") : null;
  const chatStatus = root.querySelector("[data-chat-status]");
  const photoInput = chatForm ? chatForm.querySelector('input[name="photo"]') : null;
  const butlerPanel = root.querySelector("[data-butler-panel]");
  const butlerToggle = document.querySelector("[data-butler-toggle]");
  const butlerClose = root.querySelector("[data-butler-close]");
  const butlerForm = root.querySelector("[data-butler-form]");
  const butlerInput = butlerForm ? butlerForm.querySelector('textarea[name="input_text"]') : null;
  const butlerReqInput = butlerForm ? butlerForm.querySelector("[data-butler-request-id]") : null;
  const butlerPublicOpt = butlerForm ? butlerForm.querySelector("[data-butler-public-opt]") : null;
  const butlerStatus = root.querySelector("[data-butler-status]");
  const butlerTurns = root.querySelector("[data-butler-turns]");
  const butlerMic = root.querySelector("[data-butler-mic]");
  const ctxBanner = root.querySelector("[data-butler-context]");
  const ctxLabel = root.querySelector("[data-context-label]");
  const ctxInput = root.querySelector("[data-context-input]");
  const ctxClear = root.querySelector("[data-clear-context]");

  const makeUuid = () => {
    if (window.crypto && typeof window.crypto.randomUUID === "function") {
      return window.crypto.randomUUID();
    }
    const bytes = new Uint8Array(16);
    window.crypto.getRandomValues(bytes);
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
  };

  const csrfToken = () => {
    const el = root.querySelector('input[name="csrfmiddlewaretoken"]');
    return el ? el.value : "";
  };

  const readDraft = (key) => {
    try {
      const raw = sessionStorage.getItem(key);
      return raw ? JSON.parse(raw) : null;
    } catch (_) { return null; }
  };

  const writeDraft = (key, value) => {
    try { sessionStorage.setItem(key, JSON.stringify(value)); } catch (_) { /* ignore */ }
  };

  const dropDraft = (key) => {
    try { sessionStorage.removeItem(key); } catch (_) { /* ignore */ }
  };

  // Restore unsent drafts and their stable request IDs across reload/retry.
  const saveChatDraft = () => {
    if (!chatBody || !chatReqInput) return;
    if (!chatBody.value.trim()) {
      dropDraft(chatDraftKey);
      return;
    }
    if (!chatReqInput.value) chatReqInput.value = makeUuid();
    writeDraft(chatDraftKey, { body: chatBody.value, request_id: chatReqInput.value });
  };

  const saveButlerDraft = () => {
    if (!butlerInput || !butlerReqInput) return;
    const hasCtx = Boolean(ctxInput && ctxInput.value);
    if (!butlerInput.value.trim() && !hasCtx) {
      dropDraft(butlerDraftKey);
      return;
    }
    if (!butlerReqInput.value) butlerReqInput.value = makeUuid();
    writeDraft(butlerDraftKey, {
      input_text: butlerInput.value,
      request_id: butlerReqInput.value,
      context_id: hasCtx ? ctxInput.value : "",
      context_label: ctxLabel ? ctxLabel.textContent : "",
      allow_external_public: Boolean(butlerPublicOpt && butlerPublicOpt.checked && !hasCtx),
    });
  };

  const syncPublicOpt = () => {
    if (!butlerPublicOpt) return;
    const hasCtx = Boolean(ctxInput && ctxInput.value);
    if (hasCtx) {
      butlerPublicOpt.checked = false;
      butlerPublicOpt.disabled = true;
    } else {
      butlerPublicOpt.disabled = false;
    }
  };

  const savedChat = readDraft(chatDraftKey);
  if (savedChat && chatBody && chatReqInput) {
    chatBody.value = savedChat.body || "";
    if (savedChat.request_id) chatReqInput.value = savedChat.request_id;
  }
  const savedButler = readDraft(butlerDraftKey);
  if (savedButler && butlerInput && butlerReqInput) {
    butlerInput.value = savedButler.input_text || "";
    if (savedButler.request_id) butlerReqInput.value = savedButler.request_id;
    if (savedButler.context_id && ctxInput && ctxLabel && ctxBanner) {
      ctxInput.value = savedButler.context_id;
      ctxLabel.textContent = savedButler.context_label || "";
      ctxBanner.classList.remove("is-hidden");
    }
    if (butlerPublicOpt) butlerPublicOpt.checked = Boolean(savedButler.allow_external_public);
    syncPublicOpt();
  }

  if (chatBody) chatBody.addEventListener("input", saveChatDraft);
  if (butlerInput) butlerInput.addEventListener("input", saveButlerDraft);
  if (butlerPublicOpt) butlerPublicOpt.addEventListener("change", saveButlerDraft);

  const formatTime = (iso) => {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "";
    const now = new Date();
    const sameDay = d.toDateString() === now.toDateString();
    return sameDay
      ? d.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" })
      : d.toLocaleString("de-DE", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  };

  const localizeTimes = (container) => {
    container.querySelectorAll("time.chat-time[datetime]").forEach((el) => {
      const formatted = formatTime(el.getAttribute("datetime"));
      if (formatted) el.textContent = formatted;
    });
  };
  localizeTimes(root);

  // Monotonic read acknowledgement ONLY after actual visible display (never via GET).
  let lastAckedMessageId = "";
  const updateNavBadge = (count) => {
    const badge = document.querySelector(".app-nav .nav-badge");
    if (!badge) return;
    if (!count) badge.remove();
    else badge.textContent = String(count);
  };

  const acknowledgeVisibleRead = async () => {
    if (document.visibilityState !== "visible" || !log || !root.dataset.readUrl) return;
    const msgs = log.querySelectorAll("[data-msg-id]");
    if (!msgs.length) return;
    const latestId = msgs[msgs.length - 1].dataset.msgId;
    if (!latestId || latestId === lastAckedMessageId) return;
    const fd = new FormData();
    fd.append("csrfmiddlewaretoken", csrfToken());
    fd.append("last_message_id", latestId);
    try {
      const resp = await fetch(root.dataset.readUrl, {
        method: "POST",
        headers: { Accept: "application/json", "X-Requested-With": "fetch" },
        body: fd,
      });
      if (!resp.ok) return;
      lastAckedMessageId = latestId;
      const data = await resp.json().catch(() => ({}));
      if (typeof data.unread_count === "number") updateNavBadge(data.unread_count);
    } catch (_) { /* retry on next visible update */ }
  };

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") acknowledgeVisibleRead();
  });

  const setButlerOpen = (open) => {
    if (!butlerPanel) return;
    butlerPanel.classList.toggle("is-hidden", !open);
    if (butlerToggle) butlerToggle.setAttribute("aria-expanded", open ? "true" : "false");
    if (open && butlerInput) butlerInput.focus();
  };

  if (butlerToggle) {
    butlerToggle.addEventListener("click", () => {
      setButlerOpen(butlerPanel.classList.contains("is-hidden"));
    });
  }
  if (butlerClose) {
    butlerClose.addEventListener("click", () => setButlerOpen(false));
  }

  const selectContext = (id, sender, preview) => {
    if (!ctxInput || !ctxBanner || !ctxLabel) return;
    ctxInput.value = id;
    ctxLabel.textContent = `${sender}: ${preview}`;
    ctxBanner.classList.remove("is-hidden");
    syncPublicOpt();
    saveButlerDraft();
    setButlerOpen(true);
  };

  const clearContext = () => {
    if (!ctxInput || !ctxBanner || !ctxLabel) return;
    ctxInput.value = "";
    ctxLabel.textContent = "";
    ctxBanner.classList.add("is-hidden");
    syncPublicOpt();
    saveButlerDraft();
  };

  if (ctxClear) ctxClear.addEventListener("click", clearContext);

  root.addEventListener("click", (event) => {
    const btn = event.target.closest("[data-select-context]");
    if (!btn) return;
    const msg = btn.closest("[data-msg-id]");
    if (!msg) return;
    selectContext(msg.dataset.msgId, msg.dataset.msgSender || "", msg.dataset.msgPreview || "");
  });

  if (photoInput && chatStatus) {
    photoInput.addEventListener("change", () => {
      const file = photoInput.files && photoInput.files[0];
      chatStatus.textContent = file ? `Foto gewählt: ${file.name}` : "Fotos sind für alle im Haushalt sichtbar.";
    });
  }

  if (chatForm) {
    chatForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (chatReqInput && !chatReqInput.value) chatReqInput.value = makeUuid();
      saveChatDraft();
      const fd = new FormData(chatForm);
      if (chatStatus) chatStatus.textContent = "Wird gesendet …";
      try {
        const resp = await fetch(chatForm.action, {
          method: "POST",
          headers: { Accept: "application/json", "X-Requested-With": "fetch" },
          body: fd,
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) {
          // Keep draft & request_id intact on error so retry is safe and idempotent.
          if (chatStatus) chatStatus.textContent = data.error || "Nachricht konnte nicht gesendet werden – Entwurf erhalten.";
          return;
        }
        if (chatBody) chatBody.value = "";
        if (photoInput) photoInput.value = "";
        dropDraft(chatDraftKey);
        if (chatReqInput) chatReqInput.value = makeUuid();
        if (chatStatus) chatStatus.textContent = "Fotos sind für alle im Haushalt sichtbar.";
        await refreshMessages();
      } catch (_) {
        if (chatStatus) chatStatus.textContent = "Verbindung unterbrochen – Entwurf erhalten, erneut senden möglich.";
      }
    });
  }

  const statusUrl = (id) => root.dataset.butlerStatusTemplate.replace("00000000-0000-0000-0000-000000000000", id);
  const actionUrl = (id) => root.dataset.butlerActionTemplate.replace("00000000-0000-0000-0000-000000000000", id);

  const renderTurn = (turn) => {
    const article = document.createElement("article");
    article.className = `butler-turn butler-status-${turn.status}`;
    article.dataset.turnId = turn.id;
    article.dataset.turnStatus = turn.status;

    if (turn.context_message) {
      const p = document.createElement("p");
      p.className = "butler-turn-ctx";
      p.textContent = `Kontext (${turn.context_message.sender}): ${turn.context_message.body}`;
      article.appendChild(p);
    }
    if (turn.transcript || turn.input_text) {
      const q = document.createElement("p");
      q.className = "butler-turn-q";
      const strong = document.createElement("strong");
      strong.textContent = turn.transcript ? "Gesprochen: " : "Du: ";
      q.appendChild(strong);
      q.appendChild(document.createTextNode(turn.transcript || turn.input_text));
      article.appendChild(q);
    }
    const body = document.createElement("p");
    if (turn.reply_text) {
      body.className = "butler-turn-a";
      body.textContent = turn.reply_text;
    } else if (turn.status === "pending" || turn.status === "confirmed") {
      body.className = "muted";
      body.textContent = "Butler verarbeitet Anfrage …";
    }
    if (body.textContent) article.appendChild(body);

    if (turn.executed_summary) {
      const meta = document.createElement("p");
      meta.className = "butler-turn-meta";
      meta.textContent = turn.executed_summary;
      article.appendChild(meta);
    }

    const addActionButton = (wrap, action, label, cls) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = cls;
      btn.textContent = label;
      btn.addEventListener("click", () => runTurnAction(turn.id, action));
      wrap.appendChild(btn);
    };

    if (turn.can_confirm) {
      const wrap = document.createElement("div");
      wrap.className = "butler-turn-actions";
      addActionButton(wrap, "confirm", "Bestätigen", "primary");
      addActionButton(wrap, "cancel", "Abbrechen", "quiet");
      article.appendChild(wrap);
    } else if (turn.can_cancel) {
      const wrap = document.createElement("div");
      wrap.className = "butler-turn-actions";
      addActionButton(wrap, "cancel", "Abbrechen", "quiet");
      article.appendChild(wrap);
    } else if (turn.can_share) {
      const wrap = document.createElement("div");
      wrap.className = "butler-turn-actions";
      addActionButton(wrap, "share", "Mit Haushalt teilen", "quiet");
      article.appendChild(wrap);
    } else if (turn.shared) {
      const meta = document.createElement("p");
      meta.className = "muted butler-turn-meta";
      meta.textContent = "Mit dem Haushalt geteilt.";
      article.appendChild(meta);
    }
    return article;
  };

  const upsertTurn = (turn) => {
    if (!butlerTurns) return;
    const empty = butlerTurns.querySelector("[data-butler-empty]");
    if (empty) empty.remove();
    const existing = butlerTurns.querySelector(`[data-turn-id="${turn.id}"]`);
    const next = renderTurn(turn);
    if (existing) existing.replaceWith(next);
    else butlerTurns.prepend(next);
  };

  const pollTurn = async (turnId, attempts = 0) => {
    try {
      const resp = await fetch(statusUrl(turnId), { headers: { Accept: "application/json" } });
      if (!resp.ok) return;
      const data = await resp.json();
      if (!data.turn) return;
      upsertTurn(data.turn);
      if (data.turn.status === "pending" || data.turn.status === "confirmed") {
        if (attempts >= 16) {
          if (butlerStatus) {
            butlerStatus.textContent = "Der Butler antwortet gerade nicht. Das Familiengespräch bleibt normal nutzbar.";
          }
          return;
        }
        window.setTimeout(() => pollTurn(turnId, attempts + 1), 1000);
      } else if (butlerStatus) {
        butlerStatus.textContent = "";
      }
    } catch (_) {
      if (butlerStatus) butlerStatus.textContent = "Verbindung unterbrochen.";
    }
  };

  const runTurnAction = async (turnId, action) => {
    const fd = new FormData();
    fd.append("csrfmiddlewaretoken", csrfToken());
    fd.append("action", action);
    try {
      const resp = await fetch(actionUrl(turnId), {
        method: "POST",
        headers: { Accept: "application/json", "X-Requested-With": "fetch" },
        body: fd,
      });
      if (!resp.ok) return;
      const data = await resp.json();
      if (data.turn) {
        upsertTurn(data.turn);
        if (data.turn.status === "confirmed") pollTurn(data.turn.id, 0);
      }
      if (data.message) refreshMessages();
    } catch (_) {
      if (butlerStatus) butlerStatus.textContent = "Aktion konnte nicht gesendet werden.";
    }
  };

  const refreshMessages = async () => {
    if (!log || !root.dataset.messagesUrl) return;
    try {
      const resp = await fetch(root.dataset.messagesUrl, { headers: { Accept: "application/json" } });
      if (!resp.ok) return;
      const data = await resp.json();
      if (!Array.isArray(data.messages)) return;
      log.replaceChildren();
      if (data.messages.length === 0) {
        const p = document.createElement("p");
        p.className = "muted chat-empty";
        p.textContent = "Noch keine Nachrichten im Haushalt. Schreib einfach los.";
        log.appendChild(p);
        return;
      }
      for (const msg of data.messages) {
        const article = document.createElement("article");
        article.className = "chat-msg" + (msg.mine ? " chat-msg-mine" : "") + (msg.sender_kind === "butler" ? " chat-msg-butler" : "");
        article.dataset.msgId = msg.id;
        article.dataset.msgSender = msg.sender;
        article.dataset.msgPreview = (msg.body || "[Foto]").slice(0, 140);
        const head = document.createElement("header");
        head.className = "chat-msg-head";
        const sender = document.createElement("strong");
        sender.className = "chat-sender";
        sender.textContent = msg.sender;
        head.appendChild(sender);
        if (msg.sender_meta) {
          const meta = document.createElement("span");
          meta.className = "chat-sender-meta";
          meta.textContent = msg.sender_meta;
          head.appendChild(meta);
        }
        const time = document.createElement("time");
        time.className = "chat-time";
        time.setAttribute("datetime", msg.created_at);
        time.textContent = formatTime(msg.created_at);
        head.appendChild(time);
        const ctxBtn = document.createElement("button");
        ctxBtn.type = "button";
        ctxBtn.className = "quiet chat-ctx-btn";
        ctxBtn.dataset.selectContext = msg.id;
        ctxBtn.textContent = "Als Kontext";
        head.appendChild(ctxBtn);
        article.appendChild(head);
        if (msg.body) {
          const p = document.createElement("p");
          p.className = "chat-body";
          p.textContent = msg.body;
          article.appendChild(p);
        }
        if (msg.photo_url) {
          const p = document.createElement("p");
          p.className = "chat-photo";
          const a = document.createElement("a");
          a.href = msg.photo_url;
          a.target = "_blank";
          a.rel = "noopener";
          const img = document.createElement("img");
          img.src = msg.photo_url;
          img.alt = msg.photo_name || "Foto";
          img.loading = "lazy";
          a.appendChild(img);
          p.appendChild(a);
          article.appendChild(p);
        }
        log.appendChild(article);
      }
      log.scrollTop = log.scrollHeight;
      acknowledgeVisibleRead();
    } catch (_) {
      /* Human chat keeps its rendered state on transient errors. */
    }
  };

  const submitButler = async (audioBlob = null) => {
    if (!butlerForm) return;
    if (butlerReqInput && !butlerReqInput.value) butlerReqInput.value = makeUuid();
    saveButlerDraft();
    const fd = new FormData(butlerForm);
    if (audioBlob) {
      fd.delete("allow_external_public");
      fd.append("audio", audioBlob, "aufnahme.webm");
    }
    if (butlerStatus) butlerStatus.textContent = "Anfrage wird gesendet …";
    try {
      const resp = await fetch(butlerForm.action, {
        method: "POST",
        headers: { Accept: "application/json", "X-Requested-With": "fetch" },
        body: fd,
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        // Keep draft and request_id intact on error/lost response so retry is idempotent.
        if (butlerStatus) butlerStatus.textContent = data.error || "Anfrage konnte nicht gesendet werden – Entwurf erhalten.";
        return;
      }
      if (butlerInput) butlerInput.value = "";
      if (butlerPublicOpt) butlerPublicOpt.checked = false;
      clearContext();
      dropDraft(butlerDraftKey);
      if (butlerReqInput) butlerReqInput.value = makeUuid();
      if (data.turn) {
        upsertTurn(data.turn);
        pollTurn(data.turn.id, 0);
      }
    } catch (_) {
      if (butlerStatus) butlerStatus.textContent = "Verbindung unterbrochen – Entwurf erhalten, erneut senden möglich.";
    }
  };

  if (butlerForm) {
    butlerForm.addEventListener("submit", (event) => {
      event.preventDefault();
      submitButler(null);
    });
  }

  // Push-to-talk local voice recording: never leaves the microphone open.
  if (butlerMic) {
    let recorder = null;
    let stream = null;
    let chunks = [];
    let stopTimer = null;

    const releaseMic = () => {
      if (stopTimer) {
        window.clearTimeout(stopTimer);
        stopTimer = null;
      }
      if (stream) {
        stream.getTracks().forEach((t) => t.stop());
        stream = null;
      }
      butlerMic.setAttribute("aria-pressed", "false");
      butlerMic.textContent = "Sprechen";
    };

    butlerMic.addEventListener("click", async () => {
      if (recorder && recorder.state === "recording") {
        recorder.stop();
        return;
      }
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === "undefined") {
        if (butlerStatus) butlerStatus.textContent = "Sprachaufnahme wird in diesem Browser nicht unterstützt.";
        return;
      }
      try {
        stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        chunks = [];
        recorder = new MediaRecorder(stream);
        recorder.addEventListener("dataavailable", (e) => {
          if (e.data && e.data.size > 0) chunks.push(e.data);
        });
        recorder.addEventListener("stop", () => {
          const mime = (recorder && recorder.mimeType) || "audio/webm";
          const blob = new Blob(chunks, { type: mime });
          recorder = null;
          releaseMic();
          if (blob.size > 0) submitButler(blob);
        });
        recorder.start();
        butlerMic.setAttribute("aria-pressed", "true");
        butlerMic.textContent = "Stopp";
        if (butlerStatus) butlerStatus.textContent = "Aufnahme läuft … erneut tippen zum Senden.";
        stopTimer = window.setTimeout(() => {
          if (recorder && recorder.state === "recording") recorder.stop();
        }, 45000);
      } catch (_) {
        releaseMic();
        if (butlerStatus) butlerStatus.textContent = "Mikrofon nicht freigegeben.";
      }
    });
  }

  root.querySelectorAll('[data-turn-status="pending"], [data-turn-status="confirmed"]').forEach((el) => {
    if (el.dataset.turnId) pollTurn(el.dataset.turnId, 0);
  });

  if (log) log.scrollTop = log.scrollHeight;
  acknowledgeVisibleRead();
  window.setInterval(() => {
    if (!document.hidden) refreshMessages();
  }, 20000);
})();
