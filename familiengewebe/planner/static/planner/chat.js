(() => {
  const MAX_AUDIO_BYTES = 2 * 1024 * 1024;
  const DEFAULT_CHAT_HINT = "Fotos sind für alle im Haushalt sichtbar.";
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
  const memberId = root.dataset.memberId || "anon";
  const chatDraftKey = `fg_chat_draft_msg_${householdId}_${memberId}`;
  const butlerDraftKey = `fg_chat_draft_butler_${householdId}_${memberId}`;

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
  const recordingStatus = "Aufnahme läuft …";
  const butlerTurns = root.querySelector("[data-butler-turns]");
  const butlerMic = root.querySelector("[data-voice-toggle]") || root.querySelector("[data-butler-mic]");
  const voiceStopBtn = root.querySelector("[data-voice-stop]");
  const voiceStateEl = root.querySelector("[data-voice-state]");
  const voiceBadgeEl = root.querySelector("[data-butler-availability-badge]");
  const butlerRetryAudio = root.querySelector("[data-butler-retry-audio]");
  const ctxBanner = root.querySelector("[data-butler-context]");
  const ctxLabel = root.querySelector("[data-context-label]");
  const ctxInput = root.querySelector("[data-context-input]");
  const ctxClear = root.querySelector("[data-clear-context]");
  const replyBanner = root.querySelector("[data-butler-reply-banner]");
  const replyLabel = root.querySelector("[data-butler-reply-label]");
  const replyInput = root.querySelector("[data-reply-turn-input]");
  const replyClear = root.querySelector("[data-clear-reply]");

  let chatAttemptSig = null;
  let butlerAttemptSig = null;
  let retainedAudioBlob = null;
  let retainedAudioVoiceReply = false;
  let chatNetworkFault = false;
  let butlerAvailable = root.dataset.butlerAvailable !== "false";
  let butlerAvailabilityState = root.dataset.butlerAvailabilityState || (butlerAvailable ? "online" : "offline");
  let butlerAvailabilityMessage = root.dataset.butlerAvailabilityMessage || "";
  const activePollers = new Set();

  // Voice conversation state machine (single token guards every async race).
  const AudioCtx = window.AudioContext || window.webkitAudioContext || null;
  let audioCtx = null;
  let voiceState = "idle";
  let voiceSessionToken = 0;
  let voiceActiveTurnId = null;
  let voiceActiveTurnToken = null;
  let activeRecording = null; // { recorder, stream, chunks, timer, discarded, token }
  let followupTimer = null;
  let activeAudioAbort = null;
  let activeAudioSource = null;

  const isPageVisible = () => document.visibilityState === "visible" && !document.hidden;
  const isButlerPanelVisible = () => !butlerPanel || !butlerPanel.classList.contains("is-hidden");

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

  const parseJsonResponse = async (resp) => {
    if (resp.redirected) {
      return { sessionExpired: true, ok: false, status: resp.status, data: null };
    }
    const ct = (resp.headers.get("content-type") || "").toLowerCase();
    if (!ct.includes("application/json")) {
      const sessionExpired = resp.status === 401 || resp.status === 403 || ct.includes("text/html");
      return { sessionExpired, ok: false, status: resp.status, data: null };
    }
    const data = await resp.json().catch(() => null);
    return { sessionExpired: false, ok: resp.ok && data !== null, status: resp.status, data };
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

  const currentChatSig = () => {
    const body = chatBody ? chatBody.value : "";
    const file = photoInput && photoInput.files && photoInput.files[0];
    const fileSig = file ? `${file.name}:${file.size}:${file.lastModified}` : "";
    return `${body}\0${fileSig}`;
  };

  const currentButlerSig = (audioBlob = null, wantVoiceReply = false) => {
    const text = butlerInput ? butlerInput.value : "";
    const ctx = ctxInput ? ctxInput.value : "";
    const rep = replyInput ? replyInput.value : "";
    const pub = Boolean(butlerPublicOpt && butlerPublicOpt.checked && !ctx && !audioBlob);
    const aud = audioBlob ? `${audioBlob.size}:${audioBlob.type}` : "";
    return `${text}\0${ctx}\0${rep}\0${pub}\0${aud}\0${Boolean(wantVoiceReply)}`;
  };

  const saveChatDraft = () => {
    if (!chatBody || !chatReqInput) return;
    const sig = currentChatSig();
    if (chatAttemptSig !== null && sig !== chatAttemptSig) {
      chatReqInput.value = makeUuid();
      chatAttemptSig = null;
    }
    if (!chatBody.value.trim()) {
      dropDraft(chatDraftKey);
      return;
    }
    if (!chatReqInput.value) chatReqInput.value = makeUuid();
    writeDraft(chatDraftKey, {
      body: chatBody.value,
      request_id: chatReqInput.value,
      attempt_sig: chatAttemptSig,
    });
  };

  const saveButlerDraft = (audioBlob = retainedAudioBlob, wantVoiceReply = retainedAudioVoiceReply) => {
    if (!butlerInput || !butlerReqInput) return;
    if (retainedAudioBlob && audioBlob === retainedAudioBlob && butlerAttemptSig !== null &&
        currentButlerSig(audioBlob, wantVoiceReply) !== butlerAttemptSig) {
      // A changed text, reply, or context is a new intent, not an audio retry.
      setRetainedAudio(null, false);
      audioBlob = null;
      wantVoiceReply = false;
    }
    const sig = currentButlerSig(audioBlob, wantVoiceReply);
    if (butlerAttemptSig !== null && sig !== butlerAttemptSig) {
      butlerReqInput.value = makeUuid();
      butlerAttemptSig = null;
    }
    const hasCtx = Boolean(ctxInput && ctxInput.value);
    const hasReply = Boolean(replyInput && replyInput.value);
    if (!butlerInput.value.trim() && !hasCtx && !hasReply) {
      dropDraft(butlerDraftKey);
      return;
    }
    if (!butlerReqInput.value) butlerReqInput.value = makeUuid();
    writeDraft(butlerDraftKey, {
      input_text: butlerInput.value,
      request_id: butlerReqInput.value,
      attempt_sig: butlerAttemptSig,
      context_id: hasCtx ? ctxInput.value : "",
      context_label: ctxLabel ? ctxLabel.textContent : "",
      reply_id: hasReply ? replyInput.value : "",
      reply_label: replyLabel ? replyLabel.textContent : "",
      allow_external_public: Boolean(butlerPublicOpt && butlerPublicOpt.checked && !hasCtx && !audioBlob),
    });
  };

  const syncPublicOpt = () => {
    if (!butlerPublicOpt) return;
    const blocked = Boolean((ctxInput && ctxInput.value) || (replyInput && replyInput.value) || retainedAudioBlob);
    if (blocked) {
      butlerPublicOpt.checked = false;
      butlerPublicOpt.disabled = true;
    } else {
      butlerPublicOpt.disabled = false;
    }
  };

  const setRetainedAudio = (blob, wantVoiceReply = false) => {
    retainedAudioBlob = blob;
    retainedAudioVoiceReply = Boolean(blob && wantVoiceReply);
    if (butlerRetryAudio) {
      butlerRetryAudio.classList.toggle("is-hidden", !blob);
    }
    syncPublicOpt();
  };

  const savedChat = readDraft(chatDraftKey);
  if (savedChat && chatBody && chatReqInput) {
    chatBody.value = savedChat.body || "";
    if (savedChat.request_id) chatReqInput.value = savedChat.request_id;
    chatAttemptSig = savedChat.attempt_sig || null;
  }
  const savedButler = readDraft(butlerDraftKey);
  if (savedButler && butlerInput && butlerReqInput) {
    butlerInput.value = savedButler.input_text || "";
    if (savedButler.request_id) butlerReqInput.value = savedButler.request_id;
    butlerAttemptSig = savedButler.attempt_sig || null;
    if (savedButler.context_id && ctxInput && ctxLabel && ctxBanner) {
      ctxInput.value = savedButler.context_id;
      ctxLabel.textContent = savedButler.context_label || "";
      ctxBanner.classList.remove("is-hidden");
    }
    if (savedButler.reply_id && replyInput && replyLabel && replyBanner) {
      replyInput.value = savedButler.reply_id;
      replyLabel.textContent = savedButler.reply_label || "";
      replyBanner.classList.remove("is-hidden");
    }
    if (butlerPublicOpt) butlerPublicOpt.checked = Boolean(savedButler.allow_external_public);
    syncPublicOpt();
  }

  if (chatBody) chatBody.addEventListener("input", saveChatDraft);
  if (butlerInput) butlerInput.addEventListener("input", () => {
    if (voiceState === "followup") stopVoiceConversation("");
    setRetainedAudio(null, false);
    saveButlerDraft();
  });
  if (butlerPublicOpt) butlerPublicOpt.addEventListener("change", () => saveButlerDraft());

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

  let lastAckedMessageId = "";
  const updateNavBadge = (count) => {
    const badge = document.querySelector(".app-nav .nav-badge");
    if (!badge) return;
    if (!count) badge.remove();
    else badge.textContent = String(count);
  };

  const isNearBottom = () => {
    if (!log) return true;
    return (log.scrollHeight - log.scrollTop - log.clientHeight) <= 48;
  };

  const lastVisibleMessageId = () => {
    if (!log) return "";
    const msgs = log.querySelectorAll("[data-msg-id]");
    if (!msgs.length) return "";
    const logRect = log.getBoundingClientRect();
    const visibleTop = Math.max(0, logRect.top);
    const visibleBottom = Math.min(window.innerHeight, logRect.bottom);
    if (logRect.height <= 0 || visibleBottom <= visibleTop) return "";
    let candidate = "";
    for (const el of msgs) {
      const rect = el.getBoundingClientRect();
      if (rect.height > 0 && rect.bottom > visibleTop && rect.top < visibleBottom && rect.bottom <= visibleBottom + 12) {
        candidate = el.dataset.msgId || candidate;
      }
    }
    return candidate;
  };

  const acknowledgeVisibleRead = async () => {
    if (document.visibilityState !== "visible" || !log || !root.dataset.readUrl) return;
    const visibleId = lastVisibleMessageId();
    if (!visibleId || visibleId === lastAckedMessageId) return;
    const fd = new FormData();
    fd.append("csrfmiddlewaretoken", csrfToken());
    fd.append("last_message_id", visibleId);
    try {
      const resp = await fetch(root.dataset.readUrl, {
        method: "POST",
        headers: { Accept: "application/json", "X-Requested-With": "fetch" },
        body: fd,
      });
      const parsed = await parseJsonResponse(resp);
      if (!parsed.ok) return;
      lastAckedMessageId = visibleId;
      if (typeof parsed.data.unread_count === "number") updateNavBadge(parsed.data.unread_count);
    } catch (_) { /* retry on next visible update */ }
  };

  const renderVoiceControls = (messageOverride = null) => {
    if (butlerMic) {
      const busy = voiceState === "checking" || voiceState === "starting" ||
        voiceState === "sending" || voiceState === "processing" ||
        voiceState === "playing" || voiceState === "followup";
      butlerMic.disabled = busy;
      butlerMic.setAttribute("aria-pressed", voiceState === "recording" ? "true" : "false");
      if (voiceState === "recording") {
        butlerMic.textContent = "Antwort anfordern";
      } else if (voiceState === "checking") {
        butlerMic.textContent = "Prüfe Butler …";
      } else if (voiceState === "starting") {
        butlerMic.textContent = "Mikrofon startet …";
      } else if (voiceState === "sending" || voiceState === "processing") {
        butlerMic.textContent = "Butler arbeitet …";
      } else if (voiceState === "playing") {
        butlerMic.textContent = "Butler spricht …";
      } else if (voiceState === "followup") {
        butlerMic.textContent = "Nächste Runde …";
      } else {
        butlerMic.textContent = "Mit Butler sprechen";
      }
    }
    if (voiceStopBtn) {
      voiceStopBtn.classList.toggle("is-hidden", voiceState === "idle");
    }
    if (voiceStateEl && messageOverride !== null) {
      voiceStateEl.textContent = messageOverride;
    }
  };

  const applyButlerAvailability = (avail) => {
    if (!avail || typeof avail !== "object") return;
    const prevAvailable = butlerAvailable;
    const prevState = butlerAvailabilityState;
    const prevMessage = butlerAvailabilityMessage;
    butlerAvailable = Boolean(avail.available);
    butlerAvailabilityState = String(avail.state || (butlerAvailable ? "online" : "offline"));
    butlerAvailabilityMessage = String(avail.message || "");
    root.dataset.butlerAvailable = butlerAvailable ? "true" : "false";
    root.dataset.butlerAvailabilityState = butlerAvailabilityState;
    root.dataset.butlerAvailabilityMessage = butlerAvailabilityMessage;
    if (voiceBadgeEl) {
      voiceBadgeEl.textContent = String(avail.label || (butlerAvailable ? "Lokaler Butler bereit" : "Lokaler Butler nicht erreichbar"));
      voiceBadgeEl.className = `butler-availability-badge butler-availability-${butlerAvailabilityState}`;
    }
    if (voiceState === "idle" && voiceStateEl &&
        (prevAvailable !== butlerAvailable || prevState !== butlerAvailabilityState || !butlerAvailable)) {
      voiceStateEl.textContent = butlerAvailable
        ? "Bereit für ein privates Sprachgespräch. Aufnahme startet erst nach deinem Tippen."
        : (butlerAvailabilityMessage || "Der lokale Butler ist gerade nicht erreichbar.");
    }
    if (!butlerAvailable && butlerStatus && !butlerStatus.textContent) {
      butlerStatus.textContent = butlerAvailabilityMessage;
    } else if (butlerAvailable && butlerStatus && butlerStatus.textContent === prevMessage) {
      butlerStatus.textContent = "";
    }
  };

  const refreshButlerAvailability = async () => {
    const url = root.dataset.butlerAvailabilityUrl;
    if (!url) return butlerAvailable;
    try {
      const resp = await fetch(url, {
        headers: { Accept: "application/json" },
        cache: "no-store",
        credentials: "same-origin",
      });
      const parsed = await parseJsonResponse(resp);
      if (parsed.sessionExpired) {
        if (butlerStatus) butlerStatus.textContent = "Sitzung abgelaufen – bitte neu anmelden.";
        return false;
      }
      if (parsed.ok && parsed.data && parsed.data.butler_availability) {
        applyButlerAvailability(parsed.data.butler_availability);
        return Boolean(parsed.data.butler_availability.available);
      }
    } catch (_) { /* keep last known state */ }
    return butlerAvailable;
  };

  const stopStreamTracks = (stream) => {
    if (!stream) return;
    stream.getTracks().forEach((t) => {
      try { t.stop(); } catch (_) { /* ignore */ }
    });
  };

  const cleanupRecording = (recSession) => {
    if (!recSession) return;
    if (recSession.timer !== null) {
      window.clearTimeout(recSession.timer);
      recSession.timer = null;
    }
    stopStreamTracks(recSession.stream);
    recSession.stream = null;
    if (activeRecording === recSession) {
      activeRecording = null;
    }
  };

  const stopAudioPlayback = () => {
    if (activeAudioAbort) {
      try { activeAudioAbort.abort(); } catch (_) { /* ignore */ }
      activeAudioAbort = null;
    }
    if (activeAudioSource) {
      activeAudioSource.onended = null;
      try { activeAudioSource.stop(); } catch (_) { /* already stopped */ }
      try { activeAudioSource.disconnect(); } catch (_) { /* ignore */ }
      activeAudioSource = null;
    }
  };

  const stopVoiceConversation = (reasonText = "") => {
    const wasActive = voiceState !== "idle" || Boolean(activeRecording) ||
      Boolean(activeAudioSource) || Boolean(activeAudioAbort) || Boolean(followupTimer) ||
      Boolean(voiceActiveTurnId);
    voiceSessionToken += 1;
    voiceActiveTurnId = null;
    voiceActiveTurnToken = null;
    if (followupTimer) {
      window.clearTimeout(followupTimer);
      followupTimer = null;
    }
    stopAudioPlayback();
    const recSession = activeRecording;
    activeRecording = null;
    if (recSession) {
      if (butlerStatus && butlerStatus.textContent === recordingStatus) {
        butlerStatus.textContent = reasonText || "";
      }
      recSession.discarded = true;
      if (recSession.timer !== null) {
        window.clearTimeout(recSession.timer);
        recSession.timer = null;
      }
      if (recSession.recorder && recSession.recorder.state === "recording") {
        try { recSession.recorder.stop(); } catch (_) { /* ignore */ }
      }
      stopStreamTracks(recSession.stream);
      recSession.stream = null;
      recSession.chunks.length = 0;
    }
    voiceState = "idle";
    if (wasActive && reasonText) {
      renderVoiceControls(reasonText);
    } else if (wasActive) {
      renderVoiceControls(
        butlerAvailable
          ? "Bereit für ein privates Sprachgespräch. Aufnahme startet erst nach deinem Tippen."
          : (butlerAvailabilityMessage || "Der lokale Butler ist gerade nicht erreichbar.")
      );
    } else {
      renderVoiceControls(null);
    }
  };

  document.addEventListener("visibilitychange", () => {
    if (!isPageVisible()) {
      stopVoiceConversation("Sprachgespräch beendet (Seitenwechsel).");
    } else {
      acknowledgeVisibleRead();
    }
  });
  window.addEventListener("pagehide", () => {
    stopVoiceConversation("Sprachgespräch beendet (Seitenwechsel).");
  });
  window.addEventListener("beforeunload", () => {
    stopVoiceConversation("");
  });
  if (log) {
    log.addEventListener("scroll", () => {
      acknowledgeVisibleRead();
    }, { passive: true });
  }

  const setButlerOpen = (open, { focusInput = true } = {}) => {
    if (!butlerPanel) return;
    butlerPanel.classList.toggle("is-hidden", !open);
    if (butlerToggle) butlerToggle.setAttribute("aria-expanded", open ? "true" : "false");
    if (open && focusInput && butlerInput) butlerInput.focus();
  };

  if (butlerToggle) {
    butlerToggle.addEventListener("click", () => {
      const opening = butlerPanel.classList.contains("is-hidden");
      if (!opening) stopVoiceConversation("Sprachgespräch beendet.");
      setButlerOpen(opening);
    });
  }
  if (butlerClose) {
    butlerClose.addEventListener("click", () => {
      stopVoiceConversation("Sprachgespräch beendet.");
      setButlerOpen(false);
    });
  }

  // A preferred personal Dot is a client-side navigation target only.
  // Never send draft text, audio, or third-party member identifiers with it.
  const initAssistantChoice = () => {
    const choice = root.querySelector("[data-assistant-choice]");
    if (!choice || memberId === "anon" || householdId === "default") return;
    const link = choice.querySelector("[data-assistant-link]");
    const input = choice.querySelector("[data-assistant-input]");
    const save = choice.querySelector("[data-assistant-save]");
    const remove = choice.querySelector("[data-assistant-remove]");
    const route = choice.querySelector("[data-assistant-route]");
    const status = choice.querySelector("[data-assistant-settings-status]");
    const settings = choice.querySelector("[data-assistant-settings]");
    if (!link || !input || !save || !remove || !route || !status || !settings) return;
    const key = `fg_preferred_dot_${householdId}_${memberId}`;
    const canonicalDot = (raw) => {
      try {
        const url = new URL(String(raw).trim());
        if (url.protocol !== "https:" || url.host !== "chatgpt.com" || url.pathname !== "/dots" ||
            url.username || url.password || url.hash) return "";
        if (Array.from(url.searchParams.keys()).some((k) => !["id", "message_id"].includes(k))) return "";
        if (url.searchParams.getAll("id").length !== 1 || url.searchParams.getAll("message_id").length > 1) return "";
        const id = url.searchParams.get("id") || "";
        if (!/^[A-Za-z0-9_~-]{1,160}$/.test(id)) return "";
        // Drop the optional message anchor. It is not needed to open the personal Dot.
        return "https://chatgpt.com/dots?id=" + encodeURIComponent(id);
      } catch (_) { return ""; }
    };
    const show = (url) => {
      link.hidden = !url;
      if (url) link.href = url;
      else link.removeAttribute("href");
      input.value = url || "";
      route.textContent = url ? "Bevorzugt: dein eigener Dot · lokal verfügbar" : "Lokaler Butler · ohne externe Anmeldung";
      remove.disabled = !url;
    };
    let initial = "";
    try { initial = canonicalDot(localStorage.getItem(key) || ""); } catch (_) { /* local route remains available */ }
    show(initial);
    choice.hidden = false;
    save.addEventListener("click", () => {
      const url = canonicalDot(input.value);
      if (!url) {
        status.textContent = "Bitte einen gültigen Link zu deinem eigenen Dot-Dialog eintragen.";
        return;
      }
      try {
        localStorage.setItem(key, url);
        show(url);
        status.textContent = "Für dieses Mitglied auf diesem Gerät gemerkt. Die lokale Unterhaltung bleibt verfügbar.";
        settings.open = false;
      } catch (_) {
        status.textContent = "Das Gerät erlaubt keine dauerhafte Speicherung. Die lokale Unterhaltung bleibt verfügbar.";
      }
    });
    remove.addEventListener("click", () => {
      try {
        localStorage.removeItem(key);
        show("");
        status.textContent = "Persönlichen Assistenten auf diesem Gerät entfernt.";
      } catch (_) {
        status.textContent = "Die Geräteeinstellung konnte nicht entfernt werden.";
      }
    });
  };
  initAssistantChoice();

  const clearReplyBinding = () => {
    if (!replyInput || !replyBanner || !replyLabel) return;
    replyInput.value = "";
    replyLabel.textContent = "";
    replyBanner.classList.add("is-hidden");
    syncPublicOpt();
    saveButlerDraft();
  };

  const selectReplyBinding = (turnId, promptText) => {
    if (!replyInput || !replyBanner || !replyLabel) return;
    clearContext();
    replyInput.value = turnId;
    replyLabel.textContent = promptText || "Fehlende Angabe ergänzen";
    replyBanner.classList.remove("is-hidden");
    syncPublicOpt();
    saveButlerDraft();
    setButlerOpen(true);
  };

  if (replyClear) replyClear.addEventListener("click", clearReplyBinding);

  const selectContext = (id, sender, preview) => {
    if (!ctxInput || !ctxBanner || !ctxLabel) return;
    clearReplyBinding();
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

  const removePhotoUrl = (msgId) => (
    root.dataset.removePhotoTemplate
      ? root.dataset.removePhotoTemplate.replace("00000000-0000-0000-0000-000000000000", msgId)
      : ""
  );

  const removeChatPhoto = async (msgId) => {
    const url = removePhotoUrl(msgId);
    if (!url) return;
    const fd = new FormData();
    fd.append("csrfmiddlewaretoken", csrfToken());
    try {
      const resp = await fetch(url, {
        method: "POST",
        headers: { Accept: "application/json", "X-Requested-With": "fetch" },
        body: fd,
      });
      const parsed = await parseJsonResponse(resp);
      if (parsed.sessionExpired) {
        if (chatStatus) chatStatus.textContent = "Sitzung abgelaufen – bitte neu anmelden.";
        return;
      }
      if (!parsed.ok || !parsed.data || !parsed.data.message) {
        if (chatStatus) chatStatus.textContent = "Foto konnte nicht entfernt werden.";
        return;
      }
      await refreshMessages({ forceScroll: false });
    } catch (_) {
      if (chatStatus) chatStatus.textContent = "Verbindung unterbrochen – Foto konnte nicht entfernt werden.";
    }
  };

  root.addEventListener("click", (event) => {
    const ctxBtn = event.target.closest("[data-select-context]");
    if (ctxBtn) {
      const msg = ctxBtn.closest("[data-msg-id]");
      if (msg) selectContext(msg.dataset.msgId, msg.dataset.msgSender || "", msg.dataset.msgPreview || "");
      return;
    }
    const replyBtn = event.target.closest("[data-reply-clarify]");
    if (replyBtn) {
      selectReplyBinding(replyBtn.dataset.replyClarify || "", replyBtn.dataset.replyPrompt || "");
      return;
    }
    const playBtn = event.target.closest("[data-play-reply-audio]");
    if (playBtn) {
      const url = playBtn.dataset.playReplyAudio || "";
      if (url) {
        stopVoiceConversation("");
        unlockAudioContext();
        const token = voiceSessionToken;
        playReplyAudio(url, token).then((outcome) => {
          if (token !== voiceSessionToken) return;
          voiceState = "idle";
          if (!outcome.played && !outcome.stopped) {
            renderVoiceControls("Sprachausgabe nicht verfügbar – Antwort steht als Text bereit.");
          } else {
            renderVoiceControls("Wiedergabe beendet.");
          }
        });
      }
      return;
    }
    const rmBtn = event.target.closest("[data-remove-photo]");
    if (rmBtn) {
      event.preventDefault();
      removeChatPhoto(rmBtn.dataset.removePhoto || "");
    }
  });

  if (photoInput && chatStatus) {
    photoInput.addEventListener("change", () => {
      saveChatDraft();
      const file = photoInput.files && photoInput.files[0];
      chatStatus.textContent = file ? `Foto gewählt: ${file.name}` : DEFAULT_CHAT_HINT;
    });
  }

  if (chatForm) {
    chatForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (chatReqInput && !chatReqInput.value) chatReqInput.value = makeUuid();
      const submittedSig = currentChatSig();
      chatAttemptSig = submittedSig;
      saveChatDraft();
      const submittedId = chatReqInput ? chatReqInput.value : "";
      const sameAttempt = () => currentChatSig() === submittedSig &&
          (!chatReqInput || chatReqInput.value === submittedId);
      const fd = new FormData(chatForm);
      if (chatStatus) chatStatus.textContent = "Wird gesendet …";
      try {
        const resp = await fetch(chatForm.action, {
          method: "POST",
          headers: { Accept: "application/json", "X-Requested-With": "fetch" },
          body: fd,
        });
        const parsed = await parseJsonResponse(resp);
        if (parsed.sessionExpired) {
          if (chatStatus) chatStatus.textContent = "Sitzung abgelaufen – Entwurf erhalten. Bitte neu anmelden.";
          return;
        }
        if (parsed.status === 409) {
          if (sameAttempt()) {
            if (chatReqInput) chatReqInput.value = makeUuid();
            chatAttemptSig = null;
            saveChatDraft();
          }
          await refreshMessages({ forceScroll: false });
          if (chatStatus) {
            chatStatus.textContent = "Eine frühere Nachricht mit dieser Kennung ist bereits angekommen – Verlauf aktualisiert, Entwurf bereit.";
          }
          return;
        }
        if (!parsed.ok || !parsed.data || !parsed.data.message || typeof parsed.data.message.id !== "string") {
          const msg = (parsed.data && parsed.data.error) || "Nachricht konnte nicht bestätigt werden – Entwurf erhalten.";
          if (chatStatus) chatStatus.textContent = msg;
          return;
        }
        // Acknowledge only the draft actually sent by this request. A newer
        // in-flight message keeps its own UUID even if its response is lost.
        if (sameAttempt()) {
          chatAttemptSig = null;
          if (photoInput) photoInput.value = "";
          if (chatReqInput) chatReqInput.value = makeUuid();
          if (chatBody) chatBody.value = "";
          dropDraft(chatDraftKey);
          chatNetworkFault = false;
          if (chatStatus) chatStatus.textContent = DEFAULT_CHAT_HINT;
        }
        await refreshMessages({ forceScroll: true });
      } catch (_) {
        chatNetworkFault = true;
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

    if (turn.route_label) {
      const routeEl = document.createElement("p");
      routeEl.className = "muted butler-turn-meta";
      routeEl.dataset.turnRoute = turn.route_kind || "";
      routeEl.textContent = turn.route_label;
      article.appendChild(routeEl);
    }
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
    } else if (turn.status === "pending" || turn.status === "confirmed" || turn.status === "executing") {
      body.className = "muted";
      body.textContent = turn.status === "executing" ? "Butler führt Änderung aus …" : "Butler verarbeitet Anfrage …";
    }
    if (body.textContent) article.appendChild(body);
    if (turn.status_note) {
      const note = document.createElement("p");
      note.className = "muted butler-turn-meta";
      note.textContent = turn.status_note;
      article.appendChild(note);
    }

    if (turn.executed_summary) {
      const meta = document.createElement("p");
      meta.className = "butler-turn-meta";
      meta.textContent = turn.executed_summary;
      article.appendChild(meta);
    }

    if (turn.has_reply_audio && turn.reply_audio_url) {
      const audioWrap = document.createElement("div");
      audioWrap.className = "butler-turn-actions";
      const playBtn = document.createElement("button");
      playBtn.type = "button";
      playBtn.className = "quiet";
      playBtn.dataset.playReplyAudio = turn.reply_audio_url;
      playBtn.dataset.playTurnId = turn.id;
      playBtn.textContent = "Antwort anhören";
      audioWrap.appendChild(playBtn);
      article.appendChild(audioWrap);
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
    } else if (turn.can_reply_clarify) {
      const wrap = document.createElement("div");
      wrap.className = "butler-turn-actions";
      const replyBtn = document.createElement("button");
      replyBtn.type = "button";
      replyBtn.className = "primary";
      replyBtn.dataset.replyClarify = turn.id;
      replyBtn.dataset.replyPrompt = (turn.reply_text || "").slice(0, 100);
      replyBtn.textContent = "Antworten";
      wrap.appendChild(replyBtn);
      if (turn.can_cancel) addActionButton(wrap, "cancel", "Abbrechen", "quiet");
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

  const nextPollDelay = (attempts) => {
    if (attempts < 10) return 1000;
    if (attempts < 25) return 2000;
    if (attempts < 55) return 4000;
    return 10000;
  };

  const pollTurn = async (turnId, attempts = 0) => {
    if (attempts === 0 && activePollers.has(turnId)) return;
    activePollers.add(turnId);
    const isCurrentVoiceTurn = () => (
      voiceActiveTurnId === turnId && voiceActiveTurnToken === voiceSessionToken
    );
    try {
      const resp = await fetch(statusUrl(turnId), {
        headers: { Accept: "application/json" },
        cache: "no-store",
        credentials: "same-origin",
      });
      const parsed = await parseJsonResponse(resp);
      if (parsed.sessionExpired) {
        activePollers.delete(turnId);
        if (isCurrentVoiceTurn()) stopVoiceConversation("Sitzung abgelaufen – bitte neu anmelden.");
        if (butlerStatus) butlerStatus.textContent = "Sitzung abgelaufen – bitte neu anmelden.";
        return;
      }
      if (!parsed.ok || !parsed.data || !parsed.data.turn) {
        activePollers.delete(turnId);
        if (isCurrentVoiceTurn()) stopVoiceConversation("Antwortstatus konnte nicht geladen werden.");
        return;
      }
      if (parsed.data.butler_availability) {
        applyButlerAvailability(parsed.data.butler_availability);
      }
      const turn = parsed.data.turn;
      upsertTurn(turn);
      if (turn.status === "pending" || turn.status === "confirmed" || turn.status === "executing") {
        if ((turn.status === "pending" || turn.status === "confirmed") && !butlerAvailable) {
          const msg = turn.status_note || butlerAvailabilityMessage || "Der lokale Butler ist gerade nicht erreichbar.";
          if (butlerStatus && (voiceState === "idle" || isCurrentVoiceTurn())) butlerStatus.textContent = msg;
          if (isCurrentVoiceTurn()) {
            stopVoiceConversation(msg);
          }
          if (attempts >= 12) {
            activePollers.delete(turnId);
            return;
          }
        } else if (attempts >= 15 && butlerStatus && (voiceState === "idle" || isCurrentVoiceTurn())) {
          butlerStatus.textContent = turn.status_note || "Butler arbeitet noch – Antwort erscheint automatisch.";
        }
        if (attempts >= 80) {
          activePollers.delete(turnId);
          if (isCurrentVoiceTurn()) {
            stopVoiceConversation("Der Butler antwortet ungewöhnlich langsam.");
          }
          if (butlerStatus && (voiceState === "idle" || isCurrentVoiceTurn())) {
            butlerStatus.textContent = "Der Butler antwortet ungewöhnlich langsam. Das Familiengespräch bleibt normal nutzbar.";
          }
          return;
        }
        window.setTimeout(() => pollTurn(turnId, attempts + 1), nextPollDelay(attempts));
      } else {
        activePollers.delete(turnId);
        if (butlerStatus && (voiceState === "idle" || isCurrentVoiceTurn())) butlerStatus.textContent = "";
        if (isCurrentVoiceTurn()) {
          handleVoiceTurnFinished(turn, voiceActiveTurnToken);
        }
      }
    } catch (_) {
      activePollers.delete(turnId);
      if (isCurrentVoiceTurn()) {
        stopVoiceConversation("Verbindung zum Server unterbrochen.");
      }
      if (butlerStatus && (voiceState === "idle" || isCurrentVoiceTurn())) {
        butlerStatus.textContent = "Verbindung zum Server unterbrochen – Status wird automatisch erneut geprüft.";
      }
    }
  };

  const runTurnAction = async (turnId, action) => {
    stopVoiceConversation("");
    const fd = new FormData();
    fd.append("csrfmiddlewaretoken", csrfToken());
    fd.append("action", action);
    try {
      const resp = await fetch(actionUrl(turnId), {
        method: "POST",
        headers: { Accept: "application/json", "X-Requested-With": "fetch" },
        body: fd,
      });
      const parsed = await parseJsonResponse(resp);
      if (parsed.sessionExpired) {
        if (butlerStatus) butlerStatus.textContent = "Sitzung abgelaufen – Aktion wurde nicht ausgeführt. Bitte neu anmelden.";
        return;
      }
      if (parsed.data && parsed.data.butler_availability) {
        applyButlerAvailability(parsed.data.butler_availability);
      }
      if (!parsed.ok || !parsed.data || !parsed.data.turn) {
        const detail = (parsed.data && parsed.data.error) || "Butler-Aktion konnte nicht ausgeführt werden.";
        if (butlerStatus) butlerStatus.textContent = detail;
        return;
      }
      upsertTurn(parsed.data.turn);
      if (butlerStatus) butlerStatus.textContent = "";
      if (parsed.data.turn.status === "confirmed" || parsed.data.turn.status === "executing") {
        pollTurn(parsed.data.turn.id, 0);
      }
      if (parsed.data.message) refreshMessages({ forceScroll: true });
    } catch (_) {
      if (butlerStatus) butlerStatus.textContent = "Verbindung unterbrochen – Aktion konnte nicht gesendet werden.";
    }
  };

  // Intercept server-rendered fallback action forms when JS is active so errors stay visible.
  root.addEventListener("submit", (event) => {
    const form = event.target.closest("[data-turn-action-form]");
    if (!form) return;
    event.preventDefault();
    const article = form.closest("[data-turn-id]");
    const actionEl = form.querySelector('input[name="action"]');
    if (article && actionEl) {
      runTurnAction(article.dataset.turnId, actionEl.value);
    }
  });

  const refreshMessages = async ({ forceScroll = false } = {}) => {
    if (!log || !root.dataset.messagesUrl) return;
    const shouldStickBottom = forceScroll || isNearBottom();
    const prevScrollTop = log.scrollTop;
    try {
      const resp = await fetch(root.dataset.messagesUrl, { headers: { Accept: "application/json" } });
      const parsed = await parseJsonResponse(resp);
      if (parsed.sessionExpired) {
        chatNetworkFault = true;
        if (chatStatus) chatStatus.textContent = "Sitzung abgelaufen – bitte neu anmelden.";
        return;
      }
      if (!parsed.ok || !parsed.data || !Array.isArray(parsed.data.messages)) {
        chatNetworkFault = true;
        if (chatStatus) chatStatus.textContent = "Familiengespräch vorübergehend nicht aktualisierbar.";
        return;
      }
      if (chatNetworkFault) {
        chatNetworkFault = false;
        const file = photoInput && photoInput.files && photoInput.files[0];
        if (chatStatus) chatStatus.textContent = file ? `Foto gewählt: ${file.name}` : DEFAULT_CHAT_HINT;
      }
      const data = parsed.data;
      if (data.butler_availability) {
        applyButlerAvailability(data.butler_availability);
      }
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
        if (msg.can_remove_photo) {
          const rmBtn = document.createElement("button");
          rmBtn.type = "button";
          rmBtn.className = "quiet chat-ctx-btn";
          rmBtn.dataset.removePhoto = msg.id;
          rmBtn.textContent = "Foto entfernen";
          head.appendChild(rmBtn);
        }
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
      if (shouldStickBottom) {
        log.scrollTop = log.scrollHeight;
      } else {
        log.scrollTop = prevScrollTop;
      }
      if (typeof data.unread_count === "number") updateNavBadge(data.unread_count);
      acknowledgeVisibleRead();
    } catch (_) {
      chatNetworkFault = true;
      if (chatStatus) {
        chatStatus.textContent = navigator.onLine === false
          ? "Offline – neue Nachrichten können derzeit nicht geladen werden."
          : "Verbindung zum Server unterbrochen – Anzeige nicht aktuell.";
      }
    }
  };

  const extensionForMime = (mime) => {
    const base = String(mime || "").split(";")[0].trim().toLowerCase();
    if (base === "audio/mp4" || base === "audio/x-m4a") return "m4a";
    if (base === "audio/aac") return "aac";
    if (base === "audio/ogg") return "ogg";
    if (base === "audio/wav" || base === "audio/x-wav") return "wav";
    return "webm";
  };

  const pickRecordingMime = () => {
    if (typeof MediaRecorder === "undefined" || typeof MediaRecorder.isTypeSupported !== "function") {
      return "";
    }
    const candidates = [
      "audio/webm;codecs=opus",
      "audio/webm",
      "audio/mp4",
      "audio/ogg;codecs=opus",
      "audio/ogg",
    ];
    for (const type of candidates) {
      try {
        if (MediaRecorder.isTypeSupported(type)) return type;
      } catch (_) { /* ignore */ }
    }
    return "";
  };

  const unlockAudioContext = () => {
    if (!AudioCtx) return null;
    try {
      if (!audioCtx || audioCtx.state === "closed") {
        audioCtx = new AudioCtx();
      }
      if (audioCtx.state === "suspended") {
        audioCtx.resume().catch(() => {});
      }
      const silent = audioCtx.createBuffer(1, 1, 22050);
      const src = audioCtx.createBufferSource();
      src.buffer = silent;
      src.connect(audioCtx.destination);
      src.start(0);
    } catch (_) { /* text fallback remains available */ }
    return audioCtx;
  };

  const decodeWavBuffer = (ctx, arrayBuffer) => new Promise((resolve, reject) => {
    try {
      const maybePromise = ctx.decodeAudioData(arrayBuffer.slice(0), resolve, reject);
      if (maybePromise && typeof maybePromise.then === "function") {
        maybePromise.then(resolve, reject);
      }
    } catch (err) {
      reject(err);
    }
  });

  const playReplyAudio = async (url, token) => {
    if (!url || !AudioCtx || token !== voiceSessionToken || !isPageVisible()) {
      return { played: false, stopped: token !== voiceSessionToken };
    }
    voiceState = "playing";
    renderVoiceControls("Butler spricht … tippe auf „Stopp“ zum Beenden.");
    const controller = new AbortController();
    activeAudioAbort = controller;
    try {
      const resp = await fetch(url, {
        headers: { Accept: "audio/wav" },
        cache: "no-store",
        credentials: "same-origin",
        signal: controller.signal,
      });
      if (activeAudioAbort === controller) activeAudioAbort = null;
      if (token !== voiceSessionToken || !isPageVisible()) {
        return { played: false, stopped: true };
      }
      if (!resp.ok) {
        return { played: false, stopped: false };
      }
      const rawBuf = await resp.arrayBuffer();
      if (token !== voiceSessionToken || !isPageVisible()) {
        return { played: false, stopped: true };
      }
      if (!audioCtx || audioCtx.state === "closed") {
        audioCtx = new AudioCtx();
      }
      if (audioCtx.state === "suspended") {
        await audioCtx.resume();
      }
      const decoded = await decodeWavBuffer(audioCtx, rawBuf);
      if (token !== voiceSessionToken || !isPageVisible()) {
        return { played: false, stopped: true };
      }
      return await new Promise((resolve) => {
        const source = audioCtx.createBufferSource();
        source.buffer = decoded;
        source.connect(audioCtx.destination);
        activeAudioSource = source;
        source.onended = () => {
          if (activeAudioSource === source) activeAudioSource = null;
          try { source.disconnect(); } catch (_) { /* ignore */ }
          resolve({ played: true, stopped: token !== voiceSessionToken });
        };
        try {
          source.start(0);
        } catch (_) {
          if (activeAudioSource === source) activeAudioSource = null;
          resolve({ played: false, stopped: false });
        }
      });
    } catch (_) {
      if (activeAudioAbort === controller) activeAudioAbort = null;
      return { played: false, stopped: token !== voiceSessionToken };
    }
  };

  const handleVoiceTurnFinished = async (turn, token) => {
    if (token !== voiceSessionToken || !isPageVisible()) {
      return;
    }
    voiceActiveTurnId = null;
    voiceActiveTurnToken = null;
    let fallbackNote = "";
    let audioPlayed = false;
    if (turn.has_reply_audio && turn.reply_audio_url) {
      const outcome = await playReplyAudio(turn.reply_audio_url, token);
      if (token !== voiceSessionToken || outcome.stopped || !isPageVisible()) {
        return;
      }
      audioPlayed = Boolean(outcome.played);
      if (!outcome.played) {
        fallbackNote = "Sprachausgabe nicht verfügbar – Antwort steht als Text bereit.";
      }
    } else if (turn.want_voice_reply && turn.status !== "failed" && turn.status !== "cancelled") {
      fallbackNote = "Sprachausgabe derzeit nicht verfügbar – Antwort steht als Text bereit.";
    }
    if (token !== voiceSessionToken || !isPageVisible()) {
      return;
    }
    if (turn.status === "needs_clarification" && turn.can_reply_clarify) {
      selectReplyBinding(turn.id, (turn.reply_text || "").slice(0, 100));
      if (!audioPlayed || !isButlerPanelVisible()) {
        voiceState = "idle";
        renderVoiceControls(
          (fallbackNote ? `${fallbackNote} ` : "") +
          "Rückfrage steht unten als Text bereit – tippe auf „Mit Butler sprechen“ oder antworte unten."
        );
        return;
      }
      voiceState = "followup";
      renderVoiceControls(
        "Rückfrage: nächste Aufnahme startet gleich – tippe auf „Stopp“ zum Beenden."
      );
      followupTimer = window.setTimeout(() => {
        followupTimer = null;
        if (token !== voiceSessionToken || !isPageVisible() || !isButlerPanelVisible()) {
          stopVoiceConversation("");
          return;
        }
        startVoiceRecording({ fromFollowup: true, expectedToken: token });
      }, 1400);
      return;
    }
    voiceState = "idle";
    if (turn.status === "needs_confirmation") {
      renderVoiceControls(
        (fallbackNote ? `${fallbackNote} ` : "") +
        "Bitte Vorschlag unten ausdrücklich bestätigen oder abbrechen."
      );
      return;
    }
    if (turn.status === "cancelled") {
      renderVoiceControls("Anfrage abgebrochen.");
      return;
    }
    if (turn.status === "failed") {
      renderVoiceControls(turn.reply_text || "Anfrage konnte nicht verarbeitet werden.");
      return;
    }
    renderVoiceControls(
      fallbackNote || "Antwort fertig. Tippe auf „Mit Butler sprechen“ für eine weitere Frage."
    );
  };

  const submitButler = async (audioBlob = null, { wantVoiceReply = false, voiceToken = null } = {}) => {
    if (!butlerForm) return;
    if (audioBlob && audioBlob.size > MAX_AUDIO_BYTES) {
      if (voiceToken !== null && voiceToken === voiceSessionToken) {
        stopVoiceConversation("Sprachaufnahme ist größer als 2 MB – bitte kürzer sprechen.");
      }
      if (butlerStatus) butlerStatus.textContent = "Sprachaufnahme ist größer als 2 MB – bitte kürzer sprechen.";
      return;
    }
    if (butlerReqInput && !butlerReqInput.value) butlerReqInput.value = makeUuid();
    const submittedSig = currentButlerSig(audioBlob, wantVoiceReply);
    butlerAttemptSig = submittedSig;
    saveButlerDraft(audioBlob, wantVoiceReply);
    const submittedId = butlerReqInput ? butlerReqInput.value : "";
    const sameAttempt = () => currentButlerSig(audioBlob, wantVoiceReply) === submittedSig &&
        (!butlerReqInput || butlerReqInput.value === submittedId);
    const retainFailedRecording = () => {
      if (audioBlob && sameAttempt()) setRetainedAudio(audioBlob, wantVoiceReply);
    };
    const fd = new FormData(butlerForm);
    if (audioBlob) {
      fd.delete("allow_external_public");
      const ext = extensionForMime(audioBlob.type);
      fd.append("audio", audioBlob, `aufnahme.${ext}`);
    }
    if (wantVoiceReply) {
      fd.append("want_voice_reply", "yes");
    }
    if (butlerStatus) butlerStatus.textContent = "Anfrage wird gesendet …";
    if (voiceToken !== null && voiceToken === voiceSessionToken) {
      voiceState = "sending";
      renderVoiceControls("Sprachaufnahme wird übertragen …");
    }
    try {
      const resp = await fetch(butlerForm.action, {
        method: "POST",
        headers: { Accept: "application/json", "X-Requested-With": "fetch" },
        body: fd,
      });
      const parsed = await parseJsonResponse(resp);
      if (parsed.sessionExpired) {
        retainFailedRecording();
        if (voiceToken !== null && voiceToken === voiceSessionToken) {
          stopVoiceConversation("Sitzung abgelaufen – Entwurf erhalten. Bitte neu anmelden.");
        }
        if (butlerStatus) butlerStatus.textContent = "Sitzung abgelaufen – Entwurf erhalten. Bitte neu anmelden.";
        return;
      }
      if (parsed.data && parsed.data.butler_availability) {
        applyButlerAvailability(parsed.data.butler_availability);
      }
      if (parsed.status === 409) {
        if (sameAttempt()) {
          retainFailedRecording();
          if (butlerReqInput) butlerReqInput.value = makeUuid();
          // The explicit retry recording remains bound to its unchanged input
          // even after a conflict requires a new request ID.
          butlerAttemptSig = audioBlob ? submittedSig : null;
          saveButlerDraft();
        }
        if (voiceToken !== null && voiceToken === voiceSessionToken) {
          stopVoiceConversation("Frühere Anfrage bereits registriert – bitte bei Bedarf erneut senden.");
        }
        if (butlerStatus && (voiceState === "idle" || voiceToken === null || voiceToken === voiceSessionToken)) {
          butlerStatus.textContent = "Eine frühere Anfrage mit dieser Kennung wurde bereits registriert – neue Kennung vergeben, bitte bei Bedarf erneut senden.";
        }
        return;
      }
      if (!parsed.ok || !parsed.data || !parsed.data.turn || typeof parsed.data.turn.id !== "string") {
        retainFailedRecording();
        const msg = (parsed.data && parsed.data.error) || "Anfrage konnte nicht bestätigt werden – Entwurf erhalten.";
        if (voiceToken !== null && voiceToken === voiceSessionToken) {
          stopVoiceConversation(msg);
        }
        if (butlerStatus && (voiceState === "idle" || voiceToken === null || voiceToken === voiceSessionToken)) {
          butlerStatus.textContent = msg;
        }
        return;
      }
      // An older successful response may still be displayed, but can never
      // overwrite an already edited or concurrently submitted newer draft.
      if (sameAttempt()) {
        butlerAttemptSig = null;
        setRetainedAudio(null, false);
        if (butlerPublicOpt) butlerPublicOpt.checked = false;
        clearContext();
        clearReplyBinding();
        if (butlerReqInput) butlerReqInput.value = makeUuid();
        if (butlerInput) butlerInput.value = "";
        dropDraft(butlerDraftKey);
      }
      const turn = parsed.data.turn;
      upsertTurn(turn);
      const isLiveVoice = voiceToken !== null && voiceToken === voiceSessionToken && isPageVisible();
      if (isLiveVoice) {
        voiceActiveTurnId = turn.id;
        voiceActiveTurnToken = voiceToken;
        voiceState = "processing";
        renderVoiceControls("Butler verarbeitet deine Sprachnachricht …");
      }
      if (turn.status === "pending" || turn.status === "confirmed" || turn.status === "executing") {
        pollTurn(turn.id, 0);
      } else if (isLiveVoice) {
        handleVoiceTurnFinished(turn, voiceToken);
      }
    } catch (_) {
      retainFailedRecording();
      if (voiceToken !== null && voiceToken === voiceSessionToken) {
        stopVoiceConversation("Verbindung unterbrochen – Aufnahme erhalten, erneut senden möglich.");
      }
      if (butlerStatus && (voiceState === "idle" || voiceToken === voiceSessionToken)) {
        butlerStatus.textContent = "Verbindung unterbrochen – Entwurf erhalten, erneut senden möglich.";
      }
    }
  };

  if (butlerForm) {
    butlerForm.addEventListener("submit", (event) => {
      event.preventDefault();
      stopVoiceConversation("");
      // "Fragen" submits only the current typed draft. The explicit retry
      // button is the only way to resend an unchanged failed recording.
      setRetainedAudio(null, false);
      saveButlerDraft();
      submitButler();
    });
  }

  if (butlerRetryAudio) {
    butlerRetryAudio.addEventListener("click", () => {
      if (retainedAudioBlob) {
        let token = null;
        if (retainedAudioVoiceReply) {
          stopVoiceConversation("");
          unlockAudioContext();
          token = voiceSessionToken;
        }
        submitButler(retainedAudioBlob, { wantVoiceReply: retainedAudioVoiceReply, voiceToken: token });
      }
    });
  }

  const startVoiceRecording = async ({ fromFollowup = false, expectedToken = null } = {}) => {
    if (!isPageVisible() || !isButlerPanelVisible()) {
      stopVoiceConversation(isPageVisible() ? "" : "Sprachgespräch beendet (Seitenwechsel).");
      return;
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === "undefined") {
      stopVoiceConversation("Sprachaufnahme wird in diesem Browser nicht unterstützt. Du kannst unten eintippen.");
      if (butlerStatus) butlerStatus.textContent = "Sprachaufnahme wird in diesem Browser nicht unterstützt.";
      return;
    }
    const token = expectedToken !== null ? expectedToken : voiceSessionToken;
    if (token !== voiceSessionToken) return;
    let checkedOffline = false;
    if (!butlerAvailable) {
      checkedOffline = true;
      voiceState = "checking";
      renderVoiceControls("Prüfe Erreichbarkeit des lokalen Butlers …");
      const online = await refreshButlerAvailability();
      if (token !== voiceSessionToken || !isPageVisible() || !isButlerPanelVisible()) return;
      if (!online) {
        stopVoiceConversation(butlerAvailabilityMessage || "Der lokale Butler ist gerade nicht erreichbar.");
        return;
      }
    }
    voiceState = "starting";
    renderVoiceControls("Mikrofon wird geöffnet …");
    let stream = null;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (_) {
      if (token !== voiceSessionToken) return;
      const msg = checkedOffline
        ? "Lokaler Butler ist wieder bereit – bitte erneut auf „Mit Butler sprechen“ tippen."
        : fromFollowup
          ? "Tippe auf „Mit Butler sprechen“, um auf die Rückfrage zu antworten."
          : "Mikrofon nicht freigegeben – du kannst die Anfrage unten eintippen.";
      stopVoiceConversation(msg);
      if (butlerStatus) butlerStatus.textContent = msg;
      return;
    }
    if (token !== voiceSessionToken || !isPageVisible() || !isButlerPanelVisible()) {
      stopStreamTracks(stream);
      return;
    }
    let recInstance = null;
    try {
      const preferredMime = pickRecordingMime();
      recInstance = preferredMime ? new MediaRecorder(stream, { mimeType: preferredMime }) : new MediaRecorder(stream);
    } catch (_) {
      try {
        recInstance = new MediaRecorder(stream);
      } catch (__) {
        stopStreamTracks(stream);
        stopVoiceConversation("Sprachaufnahme konnte nicht gestartet werden.");
        return;
      }
    }
    // Per-recorder isolated state prevents a late dataavailable/stop event from
    // mixing chunks or terminating a newly started stream or timer.
    const recSession = {
      recorder: recInstance,
      stream,
      chunks: [],
      timer: null,
      discarded: false,
      token,
    };
    activeRecording = recSession;
    recInstance.addEventListener("dataavailable", (e) => {
      if (recSession.discarded || recSession.token !== voiceSessionToken || activeRecording !== recSession) {
        return;
      }
      if (e.data && e.data.size > 0) recSession.chunks.push(e.data);
    });
    recInstance.addEventListener("stop", () => {
      const isCurrent = !recSession.discarded && recSession.token === voiceSessionToken && activeRecording === recSession;
      const mime = (recInstance && recInstance.mimeType) || "audio/webm";
      const chunksCopy = isCurrent ? recSession.chunks.slice() : [];
      recSession.chunks.length = 0;
      cleanupRecording(recSession);
      if (!isCurrent || !isPageVisible()) {
        return;
      }
      const blob = new Blob(chunksCopy, { type: mime });
      if (blob.size > 0) {
        setRetainedAudio(null, false);
        if (butlerReqInput) butlerReqInput.value = makeUuid();
        butlerAttemptSig = null;
        submitButler(blob, { wantVoiceReply: true, voiceToken: recSession.token });
      } else {
        stopVoiceConversation("Aufnahme war leer – bitte erneut tippen und sprechen.");
      }
    });
    try {
      recInstance.start();
    } catch (_) {
      recSession.discarded = true;
      cleanupRecording(recSession);
      stopVoiceConversation("Sprachaufnahme konnte nicht gestartet werden.");
      return;
    }
    voiceState = "recording";
    renderVoiceControls("Aufnahme läuft … tippe auf „Antwort anfordern“ oder auf „Stopp“.");
    if (butlerStatus) butlerStatus.textContent = recordingStatus;
    recSession.timer = window.setTimeout(() => {
      recSession.timer = null;
      if (
        !recSession.discarded &&
        activeRecording === recSession &&
        recSession.token === voiceSessionToken &&
        recInstance.state === "recording"
      ) {
        recInstance.stop();
      }
    }, 45000);
  };

  if (voiceStopBtn) {
    voiceStopBtn.addEventListener("click", () => {
      stopVoiceConversation("Sprachgespräch beendet.");
      if (butlerStatus) butlerStatus.textContent = "";
    });
  }

  // Unified explicit voice conversation button: never starts recording silently.
  if (butlerMic) {
    butlerMic.addEventListener("click", () => {
      if (
        voiceState === "recording" &&
        activeRecording &&
        activeRecording.recorder &&
        activeRecording.recorder.state === "recording"
      ) {
        activeRecording.recorder.stop();
        return;
      }
      if (voiceState !== "idle") {
        return;
      }
      setButlerOpen(true, { focusInput: false });
      stopVoiceConversation("");
      unlockAudioContext();
      startVoiceRecording({ fromFollowup: false, expectedToken: voiceSessionToken });
    });
  }

  if (root.dataset.butlerVoice === "1" && butlerMic) {
    setButlerOpen(true, { focusInput: false });
    if (butlerAvailable && voiceStateEl) {
      voiceStateEl.textContent = "Tippe auf „Mit Butler sprechen“, um die Aufnahme zu starten.";
    }
    butlerMic.focus();
  }

  const resumeOpenTurns = () => {
    root.querySelectorAll('[data-turn-status="pending"], [data-turn-status="confirmed"], [data-turn-status="executing"]').forEach((el) => {
      if (el.dataset.turnId && !activePollers.has(el.dataset.turnId)) {
        pollTurn(el.dataset.turnId, 0);
      }
    });
  };
  resumeOpenTurns();

  if (log) log.scrollTop = log.scrollHeight;
  acknowledgeVisibleRead();
  window.setInterval(() => {
    if (!document.hidden) {
      refreshMessages({ forceScroll: false });
      resumeOpenTurns();
    }
  }, 20000);
})();
