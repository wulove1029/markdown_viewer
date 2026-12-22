/* Line numbers, wrapping, and long-block folding beside the code copy button. */
(function () {
  "use strict";
  if (window.mdCodeBlocks) return;
  var logic = window.MarkdownViewerReading;
  var current = logic ? logic.defaultCodePrefs() : {lineNumbers: false, wordWrap: false, collapseLong: true};

  function storage() {
    try {
      return window.localStorage;
    } catch (_error) {
      return null;
    }
  }

  function sourceOf(block) {
    var pre = block.querySelector("pre");
    var text;
    if (!pre) return "";
    text = pre.innerText || pre.textContent || "";
    return logic ? logic.codeSourceFromPre(text) : text;
  }

  function publish() {
    var host, pending, code;
    if (logic) logic.saveCodePrefs(storage(), current);
    code = {
      lineNumbers: !!current.lineNumbers,
      wordWrap: !!current.wordWrap,
      collapseLong: !!current.collapseLong
    };
    host = window.__mdHostPrefs || (window.__mdHostPrefs = {});
    host.code = code;
    pending = window.__mdPendingPreviewPrefs || {};
    pending.code = code;
    window.__mdPendingPreviewPrefs = pending;
    if (typeof window.__mdFlushPreviewPrefs === "function") window.__mdFlushPreviewPrefs();
  }

  function applyBlock(block) {
    var pre = block.querySelector("pre");
    var count, long, gutter, nums, i, fold, linesBtn, wrapBtn;
    if (!pre || !logic) return;
    count = logic.lineCount(pre.textContent || "");
    long = count > logic.COLLAPSE_LINE_THRESHOLD;
    block.classList.toggle("show-lines", !!current.lineNumbers);
    block.classList.toggle("wrap-lines", !!current.wordWrap);
    block.classList.toggle("is-collapsed", !!(current.collapseLong && long));
    gutter = block.querySelector(".md-code-gutter");
    if (current.lineNumbers) {
      if (!gutter) {
        gutter = document.createElement("div");
        gutter.className = "md-code-gutter";
        gutter.setAttribute("aria-hidden", "true");
        block.insertBefore(gutter, pre);
      }
      nums = [];
      for (i = 1; i <= count; i++) nums.push(String(i));
      gutter.textContent = nums.join("\n");
    }
    fold = block.querySelector(".md-code-fold");
    if (fold) {
      fold.hidden = !long;
      fold.textContent = current.collapseLong ? "展開" : "收合";
      fold.setAttribute("aria-pressed", current.collapseLong ? "true" : "false");
    }
    linesBtn = block.querySelector(".md-code-lines");
    if (linesBtn) linesBtn.setAttribute("aria-pressed", current.lineNumbers ? "true" : "false");
    wrapBtn = block.querySelector(".md-code-wrap");
    if (wrapBtn) wrapBtn.setAttribute("aria-pressed", current.wordWrap ? "true" : "false");
  }

  function applyAll() {
    var blocks = document.querySelectorAll("div.highlight");
    var i;
    for (i = 0; i < blocks.length; i++) applyBlock(blocks[i]);
  }

  function setPrefs(next) {
    current = logic ? logic.normalizeCodePrefs(next) : next;
    publish();
    applyAll();
  }

  function button(className, label) {
    var node = document.createElement("button");
    node.type = "button";
    node.className = className;
    node.textContent = label;
    return node;
  }

  function install() {
    if (logic) current = logic.resolveCodePrefs(storage(), window.__mdHostPrefs || null);
    document.querySelectorAll("div.highlight").forEach(function (block) {
      var tools, linesBtn, wrapBtn, foldBtn, copyBtn;
      if (block.querySelector(".copy-btn")) return;
      tools = document.createElement("div");
      tools.className = "md-code-tools";
      linesBtn = button("md-code-lines", "行號");
      wrapBtn = button("md-code-wrap", "換行");
      foldBtn = button("md-code-fold", "展開");
      copyBtn = button("copy-btn", "複製");
      linesBtn.setAttribute("aria-label", "切換行號");
      wrapBtn.setAttribute("aria-label", "切換換行");
      foldBtn.setAttribute("aria-label", "展開或收合長程式碼");
      linesBtn.addEventListener("click", function () {
        setPrefs({lineNumbers: !current.lineNumbers, wordWrap: current.wordWrap, collapseLong: current.collapseLong});
      });
      wrapBtn.addEventListener("click", function () {
        setPrefs({lineNumbers: current.lineNumbers, wordWrap: !current.wordWrap, collapseLong: current.collapseLong});
      });
      foldBtn.addEventListener("click", function () {
        setPrefs({lineNumbers: current.lineNumbers, wordWrap: current.wordWrap, collapseLong: !current.collapseLong});
      });
      copyBtn.addEventListener("click", function () {
        var text = sourceOf(block);
        if (!navigator.clipboard || !navigator.clipboard.writeText) {
          copyBtn.textContent = "失敗";
          return;
        }
        navigator.clipboard.writeText(text).then(function () {
          copyBtn.textContent = "已複製";
          setTimeout(function () { copyBtn.textContent = "複製"; }, 1500);
        }).catch(function () { copyBtn.textContent = "失敗"; });
      });
      tools.append(linesBtn, wrapBtn, foldBtn, copyBtn);
      block.appendChild(tools);
      applyBlock(block);
    });
  }

  window.mdCodeBlocks = {
    install: install,
    sourceText: sourceOf,
    prefs: function () { return {lineNumbers: !!current.lineNumbers, wordWrap: !!current.wordWrap, collapseLong: !!current.collapseLong}; },
    setPrefs: setPrefs
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", install);
  else install();
})();
