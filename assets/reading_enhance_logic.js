/* Shared reading-enhance algorithms. Mirrors app/reading_enhance.py. */
(function (root) {
  "use strict";
  if (!root || root.MarkdownViewerEnhance) return;

  function nextSortState(current) {
    if (current === "asc") return "desc";
    if (current === "desc") return "none";
    return "asc";
  }

  function parseSortValue(text) {
    var raw = String(text == null ? "" : text).trim().replace(/,/g, "");
    if (raw.slice(-1) === "%") raw = raw.slice(0, -1).trim();
    if (raw !== "" && isFinite(Number(raw))) return { kind: 0, value: Number(raw) };
    return { kind: 1, value: String(text == null ? "" : text).trim().toLocaleLowerCase() };
  }

  function sortTableRows(rows, column, direction, original) {
    var count = rows.length;
    var order = original ? original.slice() : [];
    var i;
    if (!original) {
      for (i = 0; i < count; i++) order.push(i);
    }
    if (direction !== "asc" && direction !== "desc") {
      return original ? original.slice() : order;
    }
    var reverse = direction === "desc";
    order.sort(function (a, b) {
      var left = parseSortValue(rows[a] && rows[a][column]);
      var right = parseSortValue(rows[b] && rows[b][column]);
      if (left.kind !== right.kind) return left.kind - right.kind;
      if (left.value < right.value) return reverse ? 1 : -1;
      if (left.value > right.value) return reverse ? -1 : 1;
      return a - b;
    });
    return order;
  }

  function filterTableRows(rows, query) {
    var needle = String(query == null ? "" : query).trim().toLocaleLowerCase();
    var matched = [];
    var i, hay;
    if (!needle) {
      for (i = 0; i < rows.length; i++) matched.push(i);
      return matched;
    }
    for (i = 0; i < rows.length; i++) {
      hay = (rows[i] || []).join(" ").toLocaleLowerCase();
      if (hay.indexOf(needle) >= 0) matched.push(i);
    }
    return matched;
  }

  function headingLevel(tag) {
    var text = String(tag || "").toLowerCase();
    if (text.length === 2 && text.charAt(0) === "h") {
      var level = Number(text.charAt(1));
      if (level >= 1 && level <= 6) return level;
    }
    return 0;
  }

  function sectionEndIndex(levels, start) {
    if (start < 0 || start >= levels.length) return levels.length;
    var level = levels[start];
    var i;
    for (i = start + 1; i < levels.length; i++) {
      if (levels[i] <= level) return i;
    }
    return levels.length;
  }

  function ancestorIndexes(levels, target) {
    var found = [];
    if (target < 0 || target >= levels.length) return found;
    var level = levels[target];
    var i;
    for (i = target - 1; i >= 0; i--) {
      if (levels[i] < level) {
        found.push(i);
        level = levels[i];
      }
    }
    return found;
  }

  function headingsToExpand(levels, collapsed, target) {
    var closed = {};
    var i, needed = [];
    for (i = 0; i < collapsed.length; i++) closed[collapsed[i]] = true;
    if (closed[target]) needed.push(target);
    var ancestors = ancestorIndexes(levels, target);
    for (i = 0; i < ancestors.length; i++) {
      if (closed[ancestors[i]]) needed.push(ancestors[i]);
    }
    return needed;
  }

  function bionicLeadLength(word) {
    var size = String(word || "").length;
    if (size <= 1) return size;
    if (size <= 3) return 1;
    if (size <= 7) return 2;
    return Math.max(3, Math.floor(size / 2));
  }

  function bionicSegments(text) {
    var source = String(text == null ? "" : text);
    var re = /[A-Za-z]+(?:'[A-Za-z]+)?/g;
    var parts = [];
    var cursor = 0;
    var match, word, lead;
    while ((match = re.exec(source))) {
      if (match.index > cursor) parts.push({ text: source.slice(cursor, match.index), lead: false });
      word = match[0];
      lead = bionicLeadLength(word);
      parts.push({ text: word.slice(0, lead), lead: true });
      if (lead < word.length) parts.push({ text: word.slice(lead), lead: false });
      cursor = match.index + word.length;
    }
    if (cursor < source.length) parts.push({ text: source.slice(cursor), lead: false });
    return parts;
  }

  var SKIP_TAGS = {
    code: 1, pre: 1, kbd: 1, samp: 1, script: 1, style: 1, svg: 1, math: 1,
    textarea: 1, noscript: 1
  };
  var SKIP_CLASSES = {
    "md-link-preview": 1, "md-preview-minimap": 1, "md-table-toolbar": 1,
    "md-table-fullscreen": 1, "md-section-toggle": 1, "md-section-breadcrumb": 1,
    "reading-ruler": 1, "md-footnote-preview": 1, katex: 1, math: 1
  };

  function shouldSkipBionicNode(tag, className) {
    if (SKIP_TAGS[String(tag || "").toLowerCase()]) return true;
    var classes = String(className || "").split(/\s+/);
    var i;
    for (i = 0; i < classes.length; i++) {
      if (SKIP_CLASSES[classes[i]]) return true;
    }
    return false;
  }

  function clampRatio(value) {
    var number = Number(value);
    if (!isFinite(number)) return 0;
    if (number < 0) return 0;
    if (number > 1) return 1;
    return number;
  }

  function viewportIndicator(scrollY, viewHeight, docHeight) {
    var height = Math.max(Number(docHeight) || 0, 1);
    var top = clampRatio(Number(scrollY) / height);
    var span = clampRatio(Number(viewHeight) / height);
    if (top + span > 1) span = Math.max(0, 1 - top);
    return { top: top, height: span };
  }

  function minimapScrollRatio(clickY, barHeight) {
    if (!(barHeight > 0)) return 0;
    return clampRatio(Number(clickY) / Number(barHeight));
  }

  root.__mdApplyReadingEnhance = function (prefs) {
    prefs = prefs || {};
    root.__mdReadingEnhancePrefs = prefs;
    if (root.__mdEnhanceTables) root.__mdEnhanceTables();
    if (root.__mdInstallSectionCollapse) root.__mdInstallSectionCollapse();
    if (root.__mdSetBionic) root.__mdSetBionic(!!prefs.bionic);
    if (root.__mdSetMinimap) root.__mdSetMinimap(!!prefs.minimap);
    if (prefs.hoverMode === "off" && root.__mdHideLinkPreview) root.__mdHideLinkPreview();
  };

  root.MarkdownViewerEnhance = {
    nextSortState: nextSortState,
    parseSortValue: parseSortValue,
    sortTableRows: sortTableRows,
    filterTableRows: filterTableRows,
    headingLevel: headingLevel,
    sectionEndIndex: sectionEndIndex,
    ancestorIndexes: ancestorIndexes,
    headingsToExpand: headingsToExpand,
    bionicLeadLength: bionicLeadLength,
    bionicSegments: bionicSegments,
    shouldSkipBionicNode: shouldSkipBionicNode,
    viewportIndicator: viewportIndicator,
    minimapScrollRatio: minimapScrollRatio
  };
})(typeof window !== "undefined" ? window : (typeof globalThis !== "undefined" ? globalThis : this));
