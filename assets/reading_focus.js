/* Highlight the block nearest the viewport center, or under the pointer. */
(function () {
  if (window.__mdReadingFocusInstalled) {
    return;
  }
  window.__mdReadingFocusInstalled = true;

  var SELECTOR = "h1,h2,h3,h4,h5,h6,p,li,pre,blockquote,table";
  var pointerBlock = null;

  function candidates() {
    var nodes = document.querySelectorAll(SELECTOR);
    var list = [];
    for (var i = 0; i < nodes.length; i++) {
      var node = nodes[i];
      if (node.closest("#md-section-breadcrumb")) {
        continue;
      }
      if (node.querySelector(SELECTOR)) {
        continue;
      }
      list.push(node);
    }
    return list;
  }

  function blockFrom(node) {
    while (node && node !== document.body) {
      if (node.matches && node.matches(SELECTOR) && !node.querySelector(SELECTOR)) {
        return node;
      }
      node = node.parentElement;
    }
    return null;
  }

  function clearMarks() {
    var marked = document.querySelectorAll(".md-focus-block");
    for (var i = 0; i < marked.length; i++) {
      marked[i].classList.remove("md-focus-block", "md-focus-active");
    }
  }

  function update() {
    if (!document.documentElement.classList.contains("md-reading-focus")) {
      clearMarks();
      return;
    }
    var list = candidates();
    var chosen = null;
    if (pointerBlock && pointerBlock.isConnected) {
      var pointerRect = pointerBlock.getBoundingClientRect();
      if (pointerRect.bottom > 0 && pointerRect.top < window.innerHeight) {
        chosen = pointerBlock;
      }
    }
    if (!chosen) {
      var mid = window.innerHeight / 2;
      var best = Infinity;
      for (var i = 0; i < list.length; i++) {
        var rect = list[i].getBoundingClientRect();
        if (rect.bottom < 0 || rect.top > window.innerHeight) {
          continue;
        }
        var center = (rect.top + rect.bottom) / 2;
        var distance = Math.abs(center - mid);
        if (distance < best) {
          best = distance;
          chosen = list[i];
        }
      }
    }
    for (var j = 0; j < list.length; j++) {
      list[j].classList.add("md-focus-block");
      list[j].classList.toggle("md-focus-active", list[j] === chosen);
    }
  }

  window.__mdSetReadingFocus = function (enabled) {
    document.documentElement.classList.toggle("md-reading-focus", !!enabled);
    if (!enabled) {
      pointerBlock = null;
    }
    update();
  };

  var scheduled = false;
  function schedule() {
    if (scheduled) {
      return;
    }
    scheduled = true;
    window.requestAnimationFrame(function () {
      scheduled = false;
      update();
    });
  }

  document.addEventListener("scroll", function () {
    pointerBlock = null;
    schedule();
  }, true);
  window.addEventListener("resize", schedule);
  document.addEventListener("mousemove", function (event) {
    if (!document.documentElement.classList.contains("md-reading-focus")) {
      return;
    }
    var hit = document.elementFromPoint(event.clientX, event.clientY);
    pointerBlock = blockFrom(hit);
    schedule();
  }, true);
})();
