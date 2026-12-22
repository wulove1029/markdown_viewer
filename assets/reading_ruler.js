/* Translucent reading ruler. The band ignores pointer events and stays out of print. */
(function () {
  "use strict";
  if (window.mdReadingRuler) return;
  var logic = window.MarkdownViewerReading;
  var enabled = false;
  var top = 0;
  var band = null;
  var toggle = null;
  var listening = false;

  function storage() {
    try {
      return window.localStorage;
    } catch (_error) {
      return null;
    }
  }

  function lineHeight() {
    var parsed = document.body ? parseFloat(window.getComputedStyle(document.body).lineHeight) : 28;
    return isFinite(parsed) && parsed > 0 ? parsed : 28;
  }

  function typing(target) {
    if (!target) return false;
    if (target.isContentEditable) return true;
    var tag = target.tagName;
    return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";
  }

  function place(pointerY) {
    if (!band || !logic) return;
    var geo = logic.rulerGeometry(pointerY, lineHeight(), window.innerHeight || 0);
    top = geo.top;
    band.style.height = geo.height + "px";
    band.style.transform = "translate3d(0," + geo.top + "px,0)";
  }

  function onMove(event) {
    if (!enabled) return;
    place(event.clientY);
  }

  function paint() {
    document.documentElement.classList.toggle("md-ruler-on", enabled);
    if (band) band.hidden = !enabled;
    if (toggle) toggle.setAttribute("aria-pressed", enabled ? "true" : "false");
    if (enabled && !listening) {
      document.addEventListener("mousemove", onMove, {passive: true});
      listening = true;
    } else if (!enabled && listening) {
      document.removeEventListener("mousemove", onMove);
      listening = false;
    }
  }

  function publish(next) {
    var pending, host;
    enabled = !!next;
    paint();
    if (logic) logic.saveRulerEnabled(storage(), enabled);
    host = window.__mdHostPrefs || (window.__mdHostPrefs = {});
    host.ruler = enabled;
    pending = window.__mdPendingPreviewPrefs || {};
    pending.ruler = enabled;
    window.__mdPendingPreviewPrefs = pending;
    if (typeof window.__mdFlushPreviewPrefs === "function") window.__mdFlushPreviewPrefs();
  }

  function install() {
    if (!document.body || document.getElementById("md-reading-ruler")) return;
    band = document.createElement("div");
    band.id = "md-reading-ruler";
    band.className = "reading-ruler";
    band.hidden = true;
    band.setAttribute("aria-hidden", "true");
    toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "reading-ruler-toggle";
    toggle.textContent = "閱讀尺";
    toggle.setAttribute("aria-pressed", "false");
    toggle.setAttribute("aria-label", "切換閱讀尺（Alt+R）");
    toggle.addEventListener("click", function () { publish(!enabled); });
    document.body.appendChild(band);
    document.body.appendChild(toggle);
    enabled = logic ? logic.resolveRulerEnabled(storage(), window.__mdHostPrefs || null) : false;
    paint();
    if (enabled) place((window.innerHeight || 0) / 2);
    document.addEventListener("keydown", function (event) {
      var geo, height;
      if (event.altKey && !event.repeat && (event.key === "r" || event.key === "R")) {
        if (typing(document.activeElement) || (document.querySelector && document.querySelector("dialog[open]"))) return;
        event.preventDefault();
        publish(!enabled);
        return;
      }
      if (!enabled || typing(document.activeElement)) return;
      if (document.querySelector && document.querySelector("dialog[open]")) return;
      if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
      if (!logic) return;
      height = lineHeight();
      geo = logic.stepRuler(top, event.key === "ArrowDown" ? 1 : -1, height, window.innerHeight || 0, height);
      top = geo.top;
      band.style.height = geo.height + "px";
      band.style.transform = "translate3d(0," + geo.top + "px,0)";
      event.preventDefault();
    });
  }

  window.mdReadingRuler = {
    install: install,
    enabled: function () { return enabled; },
    setEnabled: publish,
    top: function () { return top; }
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", install);
  else install();
})();
