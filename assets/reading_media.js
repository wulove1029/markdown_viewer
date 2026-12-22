/* Accessible image and diagram inspection: zoom, pan, rotate, and reset. */
(function () {
  "use strict";
  if (window.readingMedia) return;
  var dialog = null;
  var previousFocus = null;
  var previousOverflow = "";
  var original = false;
  var view = {scale: 1, x: 0, y: 0, rotation: 0};
  var visual = null;
  var dragging = false;
  var dragMoved = false;
  var dragX = 0;
  var dragY = 0;

  function logic() {
    return window.MarkdownViewerReading || null;
  }

  function eligible(image) {
    return image instanceof HTMLImageElement &&
      !image.closest("a, button, [contenteditable], .mermaid, .reading-media-dialog, .annot-editor");
  }

  function install() {
    document.querySelectorAll("body img").forEach(function (image) {
      if (!eligible(image) || image.dataset.readingMedia) return;
      if (image.hasAttribute("tabindex") || image.hasAttribute("role")) return;
      image.dataset.readingMedia = "true";
      image.tabIndex = 0;
      image.setAttribute("role", "button");
      image.setAttribute("aria-haspopup", "dialog");
      image.setAttribute("aria-label", "放大圖片" + (image.alt ? "：" + image.alt : ""));
    });
    document.querySelectorAll("body svg").forEach(function (svg) {
      var host, button, rules, width, height;
      if (!svg || svg.dataset.readingSvg) return;
      if (svg.closest(".mermaid, .diagram-block, .reading-media-dialog, .katex, .md-svg-host")) return;
      rules = logic();
      width = svg.getAttribute("width");
      height = svg.getAttribute("height");
      if (rules && !rules.standaloneSvgEligible(svg.getAttribute("viewBox"), width, height)) return;
      if (!rules && !svg.getAttribute("viewBox")) return;
      host = svg.parentElement;
      if (!host || host.querySelector(":scope > .diagram-zoom")) return;
      svg.dataset.readingSvg = "true";
      host.classList.add("md-svg-host");
      button = document.createElement("button");
      button.type = "button";
      button.className = "diagram-zoom";
      button.textContent = "放大";
      button.setAttribute("aria-label", "放大圖表");
      button.addEventListener("click", function (event) {
        event.preventDefault();
        event.stopPropagation();
        openSvg(svg, svg.getAttribute("aria-label") || "圖表");
      });
      host.appendChild(button);
    });
  }

  function close() {
    if (!dialog) return;
    var closing = dialog;
    dialog = null;
    visual = null;
    dragging = false;
    closing.close();
    closing.remove();
    document.body.style.overflow = previousOverflow;
    if (previousFocus && previousFocus.isConnected) previousFocus.focus({preventScroll: true});
    previousFocus = null;
  }

  function paint() {
    var rules = logic();
    if (!visual) return;
    visual.style.transformOrigin = "center center";
    visual.style.transform = rules ? rules.lightboxTransform(view) : "";
  }

  function resetView() {
    var rules = logic();
    view = rules ? rules.resetLightbox() : {scale: 1, x: 0, y: 0, rotation: 0};
    paint();
  }

  function openShell(label, build) {
    var rules = logic();
    var toolbar, caption, mode, rotate, reset, dismiss, stage;
    if (dialog) close();
    previousFocus = document.activeElement;
    previousOverflow = document.body.style.overflow;
    original = false;
    view = rules ? rules.createLightboxView() : {scale: 1, x: 0, y: 0, rotation: 0};
    dialog = document.createElement("dialog");
    dialog.className = "reading-media-dialog";
    dialog.setAttribute("aria-label", label || "預覽");
    toolbar = document.createElement("div");
    toolbar.className = "reading-media-toolbar";
    caption = document.createElement("span");
    caption.className = "reading-media-caption";
    caption.textContent = label || "預覽";
    mode = document.createElement("button");
    mode.type = "button";
    mode.textContent = "原始大小";
    mode.setAttribute("aria-label", "切換為原始大小");
    mode.setAttribute("aria-pressed", "false");
    rotate = document.createElement("button");
    rotate.type = "button";
    rotate.textContent = "旋轉";
    rotate.setAttribute("aria-label", "旋轉 90 度（R）");
    reset = document.createElement("button");
    reset.type = "button";
    reset.textContent = "重設";
    reset.setAttribute("aria-label", "重設縮放、位置與旋轉（0）");
    dismiss = document.createElement("button");
    dismiss.type = "button";
    dismiss.textContent = "關閉";
    dismiss.setAttribute("aria-label", "關閉圖片預覽（Esc）");
    stage = document.createElement("div");
    stage.className = "reading-media-stage";
    stage.tabIndex = 0;
    stage.setAttribute("aria-label", "預覽內容，可滾輪縮放並拖曳");
    visual = build(stage, mode);
    function sizeMode() {
      if (!visual || visual.tagName !== "IMG") return;
      visual.style.width = original ? String(visual.naturalWidth || 0) + "px" : "";
      stage.classList.toggle("is-original", original);
      mode.textContent = original ? "符合寬度" : "原始大小";
      mode.setAttribute("aria-label", original ? "切換為符合寬度" : "切換為原始大小");
      mode.setAttribute("aria-pressed", original ? "true" : "false");
    }
    mode.addEventListener("click", function () {
      original = !original;
      sizeMode();
    });
    rotate.addEventListener("click", function () {
      if (rules) view = rules.rotateQuarter(view);
      paint();
    });
    reset.addEventListener("click", resetView);
    dismiss.addEventListener("click", close);
    dialog.addEventListener("cancel", function (event) {
      event.preventDefault();
      close();
    });
    dialog.addEventListener("keydown", function (event) {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        close();
        return;
      }
      if (event.key === "r" || event.key === "R") {
        event.preventDefault();
        if (rules) view = rules.rotateQuarter(view);
        paint();
      } else if (event.key === "0") {
        event.preventDefault();
        resetView();
      }
    });
    stage.addEventListener("wheel", function (event) {
      event.preventDefault();
      if (rules) view = rules.zoomByWheel(view, event.deltaY);
      paint();
    }, {passive: false});
    stage.addEventListener("pointerdown", function (event) {
      if (event.button !== 0) return;
      if (event.target.closest && event.target.closest("button")) return;
      dragging = true;
      dragMoved = false;
      dragX = event.clientX;
      dragY = event.clientY;
      stage.classList.add("is-panning");
      if (stage.setPointerCapture) stage.setPointerCapture(event.pointerId);
    });
    stage.addEventListener("pointermove", function (event) {
      var dx, dy;
      if (!dragging) return;
      dx = event.clientX - dragX;
      dy = event.clientY - dragY;
      if (dx || dy) dragMoved = true;
      dragX = event.clientX;
      dragY = event.clientY;
      if (rules) view = rules.panBy(view, dx, dy);
      paint();
    });
    function endDrag(event) {
      if (!dragging) return;
      dragging = false;
      stage.classList.remove("is-panning");
      if (event && stage.releasePointerCapture) {
        try { stage.releasePointerCapture(event.pointerId); } catch (_error) {}
      }
    }
    stage.addEventListener("pointerup", endDrag);
    stage.addEventListener("pointercancel", endDrag);
    stage.addEventListener("click", function (event) {
      if (dragMoved) {
        dragMoved = false;
        return;
      }
      if (event.target === stage) close();
    });
    dialog.addEventListener("click", function (event) {
      if (event.target === dialog) close();
    });
    if (visual) {
      visual.addEventListener("dblclick", function (event) {
        event.preventDefault();
        event.stopPropagation();
        resetView();
      });
    }
    toolbar.append(caption, mode, rotate, reset, dismiss);
    dialog.append(toolbar, stage);
    document.body.append(dialog);
    document.body.style.overflow = "hidden";
    paint();
    sizeMode();
    dialog.showModal();
    dismiss.focus({preventScroll: true});
    return true;
  }

  function open(image) {
    if (!eligible(image) || !image.currentSrc && !image.src) return false;
    return openShell(image.alt || "圖片預覽", function (stage, mode) {
      var enlarged = document.createElement("img");
      enlarged.src = image.currentSrc || image.src;
      enlarged.alt = image.alt || "";
      enlarged.draggable = false;
      enlarged.addEventListener("load", function () {
        if (!original) return;
        enlarged.style.width = String(enlarged.naturalWidth || image.naturalWidth || 0) + "px";
      });
      mode.hidden = false;
      stage.appendChild(enlarged);
      return enlarged;
    });
  }

  function openSvg(svg, title) {
    var rules = logic();
    var markup = rules ? rules.sanitizeSvgMarkup(svg && svg.outerHTML || "") : "";
    if (!markup || markup.toLowerCase().indexOf("<svg") < 0) return false;
    return openShell(title || "圖表", function (stage, mode) {
      var holder = document.createElement("div");
      holder.className = "reading-media-vector";
      holder.innerHTML = markup;
      mode.hidden = true;
      stage.appendChild(holder);
      return holder;
    });
  }

  document.addEventListener("click", function (event) {
    if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    var image = event.target;
    if (eligible(image) && image.dataset.readingMedia && open(image)) event.preventDefault();
  });
  document.addEventListener("keydown", function (event) {
    if (event.defaultPrevented || event.key !== "Enter" && event.key !== " ") return;
    var image = event.target;
    if (eligible(image) && image.dataset.readingMedia && open(image)) {
      event.preventDefault();
      event.stopPropagation();
    }
  });
  window.readingMedia = {install: install, open: open, close: close, openSvg: openSvg, resetView: resetView};
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", install);
  else install();
})();
