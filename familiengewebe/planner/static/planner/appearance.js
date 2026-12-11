// Presentation only. No fetch, writes to the planner, titles or private cache.
(() => {
  "use strict";
  const hex = /^#[0-9a-f]{6}$/i;
  const motionKey = "familiengewebe.appearance.motion";
  const dark = matchMedia("(prefers-color-scheme: dark)");
  const motion = document.getElementById("appearance-motion");
  let animate = true;
  try { animate = localStorage.getItem(motionKey) !== "off"; } catch (_) {}
  if (motion) {
    motion.checked = animate;
    motion.addEventListener("change", () => {
      animate = motion.checked;
      try { localStorage.setItem(motionKey, animate ? "on" : "off"); } catch (_) {}
      updateAttention();
    });
  }
  // A native picker complements the editable hex field. No forced default
  // color is persisted until the user actually chooses one.
  for (const field of document.querySelectorAll("[data-color-field]")) {
    const picker = document.createElement("input");
    picker.type = "color";
    picker.setAttribute("aria-label", "Farbe auswählen");
    picker.value = hex.test(field.value) ? field.value : "#808080";
    picker.addEventListener("input", () => { field.value = picker.value.toUpperCase(); });
    field.addEventListener("input", () => { if (hex.test(field.value)) picker.value = field.value; });
    field.after(picker);
  }
  const colored = Array.from(document.querySelectorAll("[data-entry-color]"));
  function updateColors() {
    const base = dark.matches ? [34, 55, 47] : [246, 244, 239];
    const weight = dark.matches ? 0.42 : 0.30;
    for (const el of colored) {
      const value = el.dataset.entryColor;
      if (!hex.test(value || "")) continue;
      const rgb = [1,3,5].map(i => parseInt(value.slice(i,i+2),16));
      const mixed = rgb.map((n,i) => Math.round(base[i]*(1-weight)+n*weight));
      const lum = mixed.map(n => n/255).map(n => n<=.04045?n/12.92:((n+.055)/1.055)**2.4);
      const l = .2126*lum[0]+.7152*lum[1]+.0722*lum[2];
      const fg = l > .179 ? "#000000" : "#FFFFFF";
      el.style.backgroundColor = "rgb("+mixed.join(",")+")";
      el.style.color = fg;
      el.classList.add("custom-entry-color");
    }
  }
  const entries = Array.from(document.querySelectorAll(".entry-appearance[data-important='true']"));
  function updateAttention() {
    const now = Date.now();
    for (const el of entries) {
      const at = Date.parse(el.dataset.attentionAt || "");
      const minutes = Number(el.dataset.warningMinutes);
      const valid = Number.isFinite(at) && Number.isInteger(minutes) && minutes>=1 && minutes<=10080;
      const open = el.dataset.done !== "true";
      const overdue = open && valid && now>=at && el.dataset.expires!=="true";
      const near = open && valid && now<at && at-now<=minutes*60000;
      el.classList.toggle("attention-near", near);
      el.classList.toggle("attention-overdue", overdue);
      el.classList.toggle("attention-pulse", near && animate);
      let label = el.querySelector(".attention-label");
      if (near || overdue) {
        if (!label) {
          label=document.createElement("small");
          label.className="attention-label";
          (el.querySelector(".item-meta") || el).append(label);
        }
        label.textContent=overdue?"! Überfällig":"! Bald fällig";
      } else if (label) label.remove();
    }
  }
  updateColors();
  dark.addEventListener("change", updateColors);
  updateAttention();
  if (entries.length) {
    // Update only the visible page; no extra worker or notification timer.
    setInterval(() => { if (!document.hidden) updateAttention(); }, 60000);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) updateAttention(); });
  }
})();
