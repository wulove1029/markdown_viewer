/* Fold reading sections from H1–H6 down to the next equal or higher heading. */
(function () {
  "use strict";
  if (window.__mdSectionCollapseInstalled) return;
  window.__mdSectionCollapseInstalled = true;

  var logic = window.MarkdownViewerEnhance;

  function headings() {
    return Array.prototype.slice.call(
      document.querySelectorAll("h1,h2,h3,h4,h5,h6")
    ).filter(function (node) {
      return !node.closest(".md-link-preview, .md-table-fullscreen, .md-section-breadcrumb");
    });
  }

  function levelsOf(nodes) {
    return nodes.map(function (node) { return logic.headingLevel(node.tagName); });
  }

  function sectionNodes(heading, nextHeading) {
    var nodes = [];
    var current = heading.nextSibling;
    while (current && current !== nextHeading) {
      nodes.push(current);
      current = current.nextSibling;
    }
    return nodes;
  }

  function setCollapsed(heading, collapsed) {
    heading.classList.toggle("md-section-collapsed", collapsed);
    var button = heading.querySelector(".md-section-toggle");
    if (button) {
      button.setAttribute("aria-expanded", collapsed ? "false" : "true");
    }
    var nodes = headings();
    var index = nodes.indexOf(heading);
    if (index < 0) return;
    var end = logic.sectionEndIndex(levelsOf(nodes), index);
    var stop = end < nodes.length ? nodes[end] : null;
    sectionNodes(heading, stop).forEach(function (node) {
      if (node.nodeType === 1) node.classList.toggle("md-section-collapsed-hidden", collapsed);
    });
  }

  function install() {
    headings().forEach(function (heading) {
      if (heading.querySelector(".md-section-toggle")) return;
      var button = document.createElement("button");
      button.type = "button";
      button.className = "md-section-toggle";
      button.setAttribute("aria-expanded", "true");
      button.setAttribute("aria-label", "摺疊或展開章節");
      button.addEventListener("click", function (event) {
        event.preventDefault();
        event.stopPropagation();
        setCollapsed(heading, !heading.classList.contains("md-section-collapsed"));
      });
      heading.insertBefore(button, heading.firstChild);
    });
  }

  function expandAll() {
    headings().forEach(function (heading) { setCollapsed(heading, false); });
  }

  function collapseAll() {
    headings().forEach(function (heading) { setCollapsed(heading, true); });
  }

  function revealHeading(target) {
    if (!target) return;
    var nodes = headings();
    var index = nodes.indexOf(target);
    if (index < 0 && target.closest) {
      target = target.closest("h1,h2,h3,h4,h5,h6") || target;
      index = nodes.indexOf(target);
    }
    if (index < 0) {
      var previous = target;
      while (previous && nodes.indexOf(previous) < 0) previous = previous.previousElementSibling;
      index = nodes.indexOf(previous);
    }
    if (index < 0) return;
    var collapsed = [];
    nodes.forEach(function (node, i) {
      if (node.classList.contains("md-section-collapsed")) collapsed.push(i);
    });
    logic.headingsToExpand(levelsOf(nodes), collapsed, index).forEach(function (i) {
      setCollapsed(nodes[i], false);
    });
  }

  window.__mdExpandAllSections = expandAll;
  window.__mdCollapseAllSections = collapseAll;
  window.__mdRevealHeading = revealHeading;
  window.__mdInstallSectionCollapse = install;
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", install);
  } else {
    install();
  }
})();
