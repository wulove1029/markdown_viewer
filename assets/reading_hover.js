/* Hover preview for footnote references and links that point into .footnotes. */
(function () {
  "use strict";
  if (window.mdFootnotePreview) return;
  var logic = window.MarkdownViewerReading;
  var card = null;
  var hideTimer = 0;
  var current = null;

  function cancelHide() {
    if (hideTimer) {
      clearTimeout(hideTimer);
      hideTimer = 0;
    }
  }

  function hide() {
    cancelHide();
    current = null;
    if (!card) return;
    card.hidden = true;
    card.innerHTML = "";
  }

  function scheduleHide() {
    cancelHide();
    hideTimer = setTimeout(hide, logic ? logic.HOVER_HIDE_MS : 220);
  }

  function ensureCard() {
    if (card) return card;
    card = document.createElement("div");
    card.className = "md-footnote-preview";
    card.setAttribute("role", "tooltip");
    card.hidden = true;
    card.addEventListener("mouseenter", cancelHide);
    card.addEventListener("mouseleave", scheduleHide);
    document.body.appendChild(card);
    return card;
  }

  function linkFrom(target) {
    if (!target || !target.closest) return null;
    return target.closest("a[href^='#']");
  }

  function show(link) {
    var notes, id, target, clone, backrefs, i, safe, node, anchor, rect, pos;
    if (!logic || !link) return;
    notes = document.querySelector(".footnotes");
    if (!notes) return;
    id = logic.footnoteTargetId(link.getAttribute("href") || "");
    target = id ? document.getElementById(id) : null;
    if (!logic.shouldPreviewFootnote(
      link.getAttribute("href") || "",
      !!(target && notes.contains(target)),
      notes.contains(link)
    )) {
      hide();
      return;
    }
    clone = target.cloneNode(true);
    backrefs = clone.querySelectorAll(".footnote-backref");
    for (i = 0; i < backrefs.length; i++) backrefs[i].remove();
    safe = logic.sanitizeHtml(clone.innerHTML);
    if (!safe || !safe.replace(/<[^>]+>/g, "").replace(/&nbsp;/g, "").trim()) {
      hide();
      return;
    }
    node = ensureCard();
    node.innerHTML = safe;
    node.hidden = false;
    anchor = link.getBoundingClientRect();
    rect = node.getBoundingClientRect();
    pos = logic.placeFloatingCard(
      {left: anchor.left, top: anchor.top, right: anchor.right, bottom: anchor.bottom},
      {width: rect.width, height: rect.height},
      {width: window.innerWidth, height: window.innerHeight},
      8
    );
    node.style.left = pos.left + "px";
    node.style.top = pos.top + "px";
    current = link;
  }

  function install() {
    if (!document.querySelector(".footnotes")) return;
    document.addEventListener("mouseover", function (event) {
      var link = linkFrom(event.target);
      if (!link || link === current) return;
      cancelHide();
      show(link);
    });
    document.addEventListener("mouseout", function (event) {
      var link = linkFrom(event.target);
      if (!link || link !== current) return;
      var next = event.relatedTarget;
      if (next && card && (next === card || card.contains(next))) return;
      scheduleHide();
    });
    document.addEventListener("scroll", hide, true);
    document.addEventListener("keydown", function (event) {
      if ((event.key !== "Escape" && event.key !== "Esc") || !card || card.hidden) return;
      event.preventDefault();
      hide();
    });
    window.addEventListener("blur", hide);
  }

  window.mdFootnotePreview = {install: install, hide: hide};
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", install);
  else install();
})();
