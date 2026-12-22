/* Click-sort, live filter, sticky header, and fullscreen table overlay. */
(function () {
  "use strict";
  if (window.__mdPreviewTablesInstalled) return;
  window.__mdPreviewTablesInstalled = true;

  var logic = window.MarkdownViewerEnhance;
  var overlay = null;

  function cellText(cell) {
    return (cell && (cell.innerText || cell.textContent) || "").trim();
  }

  function tableRows(table) {
    var body = table.tBodies[0];
    if (!body) return [];
    return Array.prototype.slice.call(body.rows);
  }

  function snapshot(table) {
    return tableRows(table).map(function (row) {
      return Array.prototype.map.call(row.cells, cellText);
    });
  }

  function applyOrder(table, order, visible) {
    var body = table.tBodies[0];
    if (!body) return;
    var rows = tableRows(table);
    var allowed = {};
    var i;
    if (visible) {
      for (i = 0; i < visible.length; i++) allowed[visible[i]] = true;
    }
    order.forEach(function (index) {
      var row = rows[index];
      if (!row) return;
      row.hidden = visible ? !allowed[index] : false;
      body.appendChild(row);
    });
  }

  function closeOverlay() {
    if (!overlay) return;
    overlay.hidden = true;
    overlay.innerHTML = "";
  }

  function openOverlay(state) {
    if (!overlay) {
      overlay = document.createElement("div");
      overlay.className = "md-table-fullscreen";
      overlay.hidden = true;
      overlay.style.position = "fixed";
      overlay.addEventListener("click", function (event) {
        if (event.target === overlay) closeOverlay();
      });
      document.body.appendChild(overlay);
    }
    overlay.innerHTML = "";
    var panel = document.createElement("div");
    panel.className = "md-table-fullscreen-panel";
    var close = document.createElement("button");
    close.type = "button";
    close.className = "md-table-fullscreen-close";
    close.textContent = "關閉";
    close.addEventListener("click", closeOverlay);
    var clone = state.table.cloneNode(true);
    panel.appendChild(close);
    panel.appendChild(clone);
    overlay.appendChild(panel);
    overlay.hidden = false;
  }

  function enhance(table) {
    if (!table || table.closest(".md-table-enhance") || table.closest(".tedit")) return;
    if (table.closest(".md-link-preview") || table.closest(".md-table-fullscreen")) return;
    var wrap = document.createElement("div");
    wrap.className = "md-table-enhance";
    var toolbar = document.createElement("div");
    toolbar.className = "md-table-toolbar";
    var filterBtn = document.createElement("button");
    filterBtn.type = "button";
    filterBtn.textContent = "篩選";
    var filter = document.createElement("input");
    filter.type = "search";
    filter.placeholder = "篩選列";
    filter.hidden = true;
    var fullBtn = document.createElement("button");
    fullBtn.type = "button";
    fullBtn.textContent = "全螢幕";
    toolbar.appendChild(filterBtn);
    toolbar.appendChild(filter);
    toolbar.appendChild(fullBtn);
    var scroll = document.createElement("div");
    scroll.className = "md-table-scroll";
    table.parentNode.insertBefore(wrap, table);
    wrap.appendChild(toolbar);
    wrap.appendChild(scroll);
    scroll.appendChild(table);

    var original = snapshot(table);
    var originalOrder = original.map(function (_row, index) { return index; });
    var state = {
      table: table,
      column: -1,
      direction: "none",
      query: "",
      original: original,
      originalOrder: originalOrder
    };
    wrap._mdTableState = state;

    function refresh() {
      var visible = logic.filterTableRows(state.original, state.query);
      var order = logic.sortTableRows(
        state.original, state.column, state.direction, state.originalOrder
      );
      applyOrder(table, order, visible);
      Array.prototype.forEach.call(table.querySelectorAll("thead th"), function (th, index) {
        if (index === state.column && state.direction !== "none") {
          th.setAttribute("data-sort", state.direction);
        } else {
          th.removeAttribute("data-sort");
        }
      });
    }

    Array.prototype.forEach.call(table.querySelectorAll("thead th"), function (th, index) {
      th.addEventListener("click", function () {
        if (state.column !== index) {
          state.column = index;
          state.direction = "asc";
        } else {
          state.direction = logic.nextSortState(state.direction);
          if (state.direction === "none") state.column = -1;
        }
        refresh();
      });
    });
    filterBtn.addEventListener("click", function () {
      filter.hidden = !filter.hidden;
      if (!filter.hidden) filter.focus();
    });
    filter.addEventListener("input", function () {
      state.query = filter.value;
      refresh();
    });
    fullBtn.addEventListener("click", function () { openOverlay(state); });
  }

  function enhanceAll() {
    Array.prototype.forEach.call(document.querySelectorAll("table"), enhance);
  }

  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") closeOverlay();
  });

  window.__mdEnhanceTables = enhanceAll;
  window.__mdTableLogic = logic;
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", enhanceAll);
  } else {
    enhanceAll();
  }
})();
