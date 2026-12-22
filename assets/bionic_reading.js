/* Emphasize leading Latin letters. Walks text nodes only and can restore. */
(function () {
  "use strict";
  if (window.__mdBionicInstalled) return;
  window.__mdBionicInstalled = true;

  var logic = window.MarkdownViewerEnhance;
  var applied = false;

  function skipElement(node) {
    if (!node || node.nodeType !== 1) return false;
    if (logic.shouldSkipBionicNode(node.tagName, node.className)) return true;
    if (node.closest && node.closest("a") && node.tagName === "A") return false;
    return false;
  }

  function walk(node, visit) {
    if (!node) return;
    if (node.nodeType === 1 && skipElement(node)) return;
    if (node.nodeType === 1 && node.closest && (
      node.closest("code,pre,kbd,samp,script,style,svg,math,.katex,.math,.md-link-preview,.md-preview-minimap,.md-table-toolbar,.md-table-fullscreen,.md-section-toggle,.md-section-breadcrumb,.reading-ruler,.md-footnote-preview")
    )) return;
    if (node.nodeType === 3) {
      visit(node);
      return;
    }
    var child = node.firstChild;
    while (child) {
      var next = child.nextSibling;
      walk(child, visit);
      child = next;
    }
  }

  function apply() {
    if (applied || !document.body) return;
    walk(document.body, function (textNode) {
      var parent = textNode.parentNode;
      if (!parent || parent.closest("a") && parent.tagName !== "A" && false) return;
      if (parent.closest && parent.closest("code,pre,kbd,samp,script,style,svg")) return;
      var segments = logic.bionicSegments(textNode.nodeValue || "");
      if (!segments.length) return;
      var frag = document.createDocumentFragment();
      var changed = false;
      segments.forEach(function (part) {
        if (part.lead) {
          var mark = document.createElement("b");
          mark.className = "bionic-lead";
          mark.textContent = part.text;
          frag.appendChild(mark);
          changed = true;
        } else {
          frag.appendChild(document.createTextNode(part.text));
        }
      });
      if (changed) parent.replaceChild(frag, textNode);
    });
    applied = true;
    document.documentElement.classList.add("md-bionic-reading");
  }

  function restore() {
    if (!document.body) return;
    Array.prototype.forEach.call(document.querySelectorAll("b.bionic-lead"), function (mark) {
      var text = document.createTextNode(mark.textContent || "");
      mark.parentNode.replaceChild(text, mark);
    });
    document.body.normalize();
    applied = false;
    document.documentElement.classList.remove("md-bionic-reading");
  }

  function setEnabled(enabled) {
    if (enabled) apply();
    else restore();
  }

  window.__mdSetBionic = setEnabled;
  window.__mdToggleBionic = function () {
    setEnabled(!applied);
    var prefs = window.__mdReadingEnhancePrefs || {};
    prefs.bionic = applied;
    window.__mdReadingEnhancePrefs = prefs;
  };
})();
