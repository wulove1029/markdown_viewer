/* Wiki / internal Markdown hover preview. Host validates paths and HTML. */
(function () {
  "use strict";
  if (window.__mdLinkPreviewInstalled) return;
  window.__mdLinkPreviewInstalled = true;

  var card = null;
  var hideTimer = 0;
  var requestSeq = 0;
  var currentHref = "";
  var bridge = null;

  function prefs() {
    return window.__mdReadingEnhancePrefs || { hoverMode: "ctrl" };
  }

  function hide() {
    if (hideTimer) {
      clearTimeout(hideTimer);
      hideTimer = 0;
    }
    currentHref = "";
    if (!card) return;
    card.hidden = true;
    card.innerHTML = "";
  }

  function scheduleHide() {
    if (hideTimer) clearTimeout(hideTimer);
    hideTimer = setTimeout(hide, 180);
  }

  function ensureCard() {
    if (card) return card;
    card = document.createElement("div");
    card.className = "md-link-preview";
    card.setAttribute("role", "tooltip");
    card.hidden = true;
    card.style.position = "fixed";
    card.addEventListener("mouseenter", function () {
      if (hideTimer) clearTimeout(hideTimer);
    });
    card.addEventListener("mouseleave", scheduleHide);
    document.body.appendChild(card);
    return card;
  }

  function placeCard(anchor) {
    var box = ensureCard();
    var rect = anchor.getBoundingClientRect();
    var top = rect.bottom + 8;
    var left = rect.left;
    box.hidden = false;
    var width = box.offsetWidth || 320;
    var height = box.offsetHeight || 120;
    if (left + width > window.innerWidth - 8) left = window.innerWidth - width - 8;
    if (top + height > window.innerHeight - 8) top = rect.top - height - 8;
    box.style.left = Math.max(8, left) + "px";
    box.style.top = Math.max(8, top) + "px";
  }

  function isInternalLink(anchor) {
    if (!anchor || !anchor.getAttribute) return false;
    if (anchor.classList && anchor.classList.contains("wikilink")) return true;
    var href = anchor.getAttribute("href") || "";
    if (!href || href.charAt(0) === "#") return false;
    if (/^https:\/\/markdown-viewer\.invalid\/wikilink\//i.test(href)) return true;
    if (/^(https?:|mailto:|javascript:|data:)/i.test(href)) return false;
    return /\.(md|markdown)(#[^]*)?$/i.test(href.split("?")[0]);
  }

  function triggerAllowed(event) {
    var mode = prefs().hoverMode || "ctrl";
    if (mode === "off") return false;
    if (mode === "hover") return true;
    return !!(event && (event.ctrlKey || event.metaKey));
  }

  function showPayload(anchor, payload) {
    var data = payload;
    if (typeof payload === "string") {
      try { data = JSON.parse(payload); } catch (error) { return; }
    }
    if (!data || !data.ok || !data.html) return;
    var box = ensureCard();
    box.innerHTML = "";
    var title = document.createElement("div");
    title.className = "md-link-preview-title";
    title.textContent = data.title || "";
    var body = document.createElement("div");
    body.className = "md-link-preview-body";
    body.innerHTML = data.html;
    box.appendChild(title);
    box.appendChild(body);
    placeCard(anchor);
  }

  function requestPreview(anchor) {
    var href = anchor.getAttribute("href") || "";
    currentHref = href;
    var seq = ++requestSeq;
    function apply(payload) {
      if (seq !== requestSeq || currentHref !== href) return;
      showPayload(anchor, payload);
    }
    if (bridge && bridge.requestLinkPreview) {
      try {
        var reply = bridge.requestLinkPreview(href);
        if (reply && typeof reply.then === "function") reply.then(apply);
        else apply(reply);
      } catch (error) {}
      return;
    }
    if (typeof window.__mdLinkPreviewHost === "function") {
      apply(window.__mdLinkPreviewHost(href));
    }
  }

  function bindBridge() {
    if (bridge || !window.qt || !window.qt.webChannelTransport || !window.QWebChannel) {
      return;
    }
    try {
      new QWebChannel(window.qt.webChannelTransport, function (channel) {
        bridge = channel.objects.bridge || null;
      });
    } catch (error) {}
  }

  document.addEventListener("mouseover", function (event) {
    var anchor = event.target && event.target.closest ? event.target.closest("a") : null;
    if (!isInternalLink(anchor) || !triggerAllowed(event)) return;
    bindBridge();
    requestPreview(anchor);
  });
  document.addEventListener("mouseout", function (event) {
    var anchor = event.target && event.target.closest ? event.target.closest("a") : null;
    if (!anchor) return;
    var next = event.relatedTarget;
    if (card && next && (card === next || card.contains(next))) return;
    if (isInternalLink(anchor)) scheduleHide();
  });
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") hide();
  });
  window.addEventListener("scroll", hide, true);
  window.__mdHideLinkPreview = hide;
})();
