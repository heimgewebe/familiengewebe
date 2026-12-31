(() => {
  const root = document.querySelector("[data-chat-root]");
  if (!root) return;

  const log = root.querySelector("[data-chat-log]");
  const chatForm = root.querySelector("[data-chat-form]");
  const photoInput = chatForm ? chatForm.querySelector('input[name="photo"]') : null;
  const photoName = root.querySelector("[data-photo-name]");
  const butlerPanel = root.querySelector("[data-butler-panel]");
  const butlerToggle = document.querySelector("[data-butler-toggle]");
  const butlerClose = root.querySelector("[data-butler-close]");
  const butlerForm = root.querySelector("[data-butler-form]");
  const butlerInput = butlerForm ? butlerForm.querySelector('textarea[name="input_text"]') : null;
  const butlerStatus = root.querySelector("[data-butler-status]");
  const butlerTurns = root.querySelector("[data-butler-turns]");
  const butlerMic = root.querySelector("[data-butler-mic]");
  const ctxBanner = root.querySelector("[data-butler-context]");
  const ctxLabel = root.querySelector("[data-context-label]");
  const ctxInput = root.querySelector("[data-context-input]");
  const ctxClear = root.querySelector("[data-clear-context]");

  const csrfToken = () => {
    const el = root.querySelector('input[name="csrfmiddlewaretoken"]');
    return el ? el.value : "";
  };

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
    setButlerOpen(true);
  };

  const clearContext = () => {
    if (!ctxInput || !ctxBanner || !ctxLabel) return;
    ctxInput.value = "";
    ctxLabel.textContent = "";
    ctxBanner.classList.add("is-hidden");
  };

  if (ctxClear) ctxClear.addEventListener("click", clearContext);

  root.addEventListener("click", (event) => {
    const btn = event.target.closest("[data-select-context]");
    if (!btn) return;
    const msg = btn.closest("[data-msg-id]");
    if (!msg) return;
    selectContext(msg.dataset.msgId, msg.dataset.msgSender || "", msg.dataset.msgPreview || "");
  });

  if (photoInput && photoName) {
    photoInput.addEventListener("change", () => {
      const file = photoInput.files && photoInput.files[0];
      photoName.textContent = file ? `Foto gewählt: ${file.name}` : "Fotos sind für alle im Haushalt sichtbar.";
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
    } catch (_) {
      /* Human chat keeps its rendered state on transient errors. */
    }
  };

  const submitButler = async (audioBlob = null) => {
    if (!butlerForm) return;
    const fd = new FormData(butlerForm);
    if (audioBlob) fd.append("audio", audioBlob, "aufnahme.webm");
    if (butlerStatus) butlerStatus.textContent = "Anfrage wird gesendet …";
    try {
      const resp = await fetch(butlerForm.action, {
        method: "POST",
        headers: { Accept: "application/json", "X-Requested-With": "fetch" },
        body: fd,
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        if (butlerStatus) butlerStatus.textContent = data.error || "Anfrage konnte nicht gesendet werden.";
        return;
      }
      if (butlerInput) butlerInput.value = "";
      clearContext();
      if (data.turn) {
        upsertTurn(data.turn);
        pollTurn(data.turn.id, 0);
      }
    } catch (_) {
      if (butlerStatus) butlerStatus.textContent = "Butler derzeit nicht erreichbar.";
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

  // Poll any already-pending turns on page load.
  root.querySelectorAll('[data-turn-status="pending"], [data-turn-status="confirmed"]').forEach((el) => {
    if (el.dataset.turnId) pollTurn(el.dataset.turnId, 0);
  });

  if (log) log.scrollTop = log.scrollHeight;
  window.setInterval(() => {
    if (!document.hidden) refreshMessages();
  }, 20000);
})();
