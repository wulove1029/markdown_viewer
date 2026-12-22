/* Fixed minimap: heading marks, highlights, viewport, click/drag scroll. */
(function () {
  "use strict";
  if (window.__mdMinimapInstalled) return;
  window.__mdMinimapInstalled = true;

  var logic = window.MarkdownViewerEnhance;
  var bar = null;
  var viewport = null;
  var dragging = false;
  var frame = 0;
  var enabled = false;

  function docHeight() {
    var root = document.documentElement;
    var body = document.body;
    return Math.max(root.scrollHeight, body ? body.scrollHeight : 0, 1);
  }

  function ensureBar() {
    if (bar) return bar;
    bar = document.createElement("div");
    bar.className = "md-preview-minimap";
    bar.hidden = true;
    bar.style.position = "fixed";
    bar.setAttribute("aria-label", "文件縮圖導覽");
    viewport = document.createElement("div");
    viewport.className = "md-preview-minimap-viewport";
    bar.appendChild(viewport);
    document.body.appendChild(bar);
    bar.addEventListener("mousedown", function (event) {
      dragging = true;
      jump(event);
      event.preventDefault();
    });
    window.addEventListener("mousemove", function (event) {
      if (dragging) jump(event);
    });
    window.addEventListener("mouseup", function () { dragging = false; });
    return bar;
  }

  function jump(event) {
    var rect = bar.getBoundingClientRect();
    var ratio = logic.minimapScrollRatio(event.clientY - rect.top, rect.height);
    var height = Math.max(docHeight() - window.innerHeight, 0);
    window.scrollTo(0, height * ratio);
  }

  function collectMarks() {
    var height = docHeight();
    var marks = [];
    Array.prototype.forEach.call(document.querySelectorAll("h1,h2,h3,h4,h5,h6"), function (node) {
      if (node.closest(".md-link-preview, .md-preview-minimap")) return;
      var top = node.getBoundingClientRect().top + window.scrollY;
      marks.push({
        kind: "heading",
        level: logic.headingLevel(node.tagName),
        ratio: top / height
      });
    });
    Array.prototype.forEach.call(
      document.querySelectorAll("mark, .annot-highlight, .search-hit"),
      function (node) {
        var top = node.getBoundingClientRect().top + window.scrollY;
        marks.push({ kind: "highlight", ratio: top / height });
      }
    );
    return marks;
  }

  function paint() {
    frame = 0;
    if (!enabled) return;
    ensureBar();
    bar.hidden = false;
    var marks = collectMarks();
    Array.prototype.forEach.call(bar.querySelectorAll(".md-preview-minimap-mark"), function (node) {
      node.remove();
    });
    marks.forEach(function (mark) {
      var dot = document.createElement("div");
      dot.className = "md-preview-minimap-mark" + (mark.kind === "highlight" ? " is-highlight" : "");
      dot.style.top = (logic.minimapScrollRatio(mark.ratio, 1) * 100) + "%";
      if (mark.level) dot.style.opacity = String(Math.max(0.35, 1 - (mark.level - 1) * 0.1));
      bar.appendChild(dot);
    });
    var view = logic.viewportIndicator(window.scrollY, window.innerHeight, docHeight());
    viewport.style.top = (view.top * 100) + "%";
    viewport.style.height = (Math.max(view.height, 0.04) * 100) + "%";
  }

  function schedule() {
    if (frame) return;
    frame = window.requestAnimationFrame(paint);
  }

  function setEnabled(next) {
    enabled = !!next;
    ensureBar();
    bar.hidden = !enabled;
    if (enabled) schedule();
  }

  window.addEventListener("scroll", schedule, { passive: true });
  window.addEventListener("resize", schedule);
  window.__mdSetMinimap = setEnabled;
  window.__mdToggleMinimap = function () {
    setEnabled(!enabled);
    var prefs = window.__mdReadingEnhancePrefs || {};
    prefs.minimap = enabled;
    window.__mdReadingEnhancePrefs = prefs;
  };
  window.__mdMinimapMarkers = collectMarks;
})();
