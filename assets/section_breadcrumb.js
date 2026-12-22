/* Current heading path. Mirrors heading_trail() in app/reading_chrome.py. */
(function () {
  if (window.__mdSectionBreadcrumbInstalled) {
    return;
  }
  window.__mdSectionBreadcrumbInstalled = true;
  if (!document.body) {
    return;
  }

  var bar = document.createElement("nav");
  bar.id = "md-section-breadcrumb";
  bar.setAttribute("aria-label", "目前章節");
  bar.hidden = true;
  bar.style.position = "fixed";
  if (document.body.firstChild) {
    document.body.insertBefore(bar, document.body.firstChild);
  } else {
    document.body.appendChild(bar);
  }

  function headingNodes() {
    return document.querySelectorAll("h1[id],h2[id],h3[id],h4[id],h5[id],h6[id]");
  }

  function levelOf(node) {
    return Number(node.tagName.substring(1));
  }

  function activeHeading(nodes) {
    var active = null;
    for (var i = 0; i < nodes.length; i++) {
      if (nodes[i].getBoundingClientRect().top <= 80) {
        active = nodes[i];
      } else {
        break;
      }
    }
    return active;
  }

  function trail(nodes, active) {
    var path = [active];
    var level = levelOf(active);
    var start = -1;
    for (var i = 0; i < nodes.length; i++) {
      if (nodes[i] === active) {
        start = i;
        break;
      }
    }
    for (var j = start - 1; j >= 0; j--) {
      var previous = levelOf(nodes[j]);
      if (previous < level) {
        path.unshift(nodes[j]);
        level = previous;
      }
    }
    return path;
  }

  function scrollToHeading(id) {
    var el = document.getElementById(id);
    if (!el) {
      return;
    }
    var reduce = window.matchMedia &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    el.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "start" });
  }

  function render() {
    var nodes = headingNodes();
    var active = nodes.length ? activeHeading(nodes) : null;
    document.documentElement.classList.toggle("md-has-breadcrumb", !!active);
    if (!active) {
      bar.hidden = true;
      bar.textContent = "";
      return;
    }
    var path = trail(nodes, active);
    bar.hidden = false;
    bar.textContent = "";
    for (var i = 0; i < path.length; i++) {
      if (i) {
        var sep = document.createElement("span");
        sep.className = "md-bc-sep";
        sep.textContent = " › ";
        sep.setAttribute("aria-hidden", "true");
        bar.appendChild(sep);
      }
      var button = document.createElement("button");
      button.type = "button";
      button.className = "md-bc-item";
      button.textContent = (path[i].textContent || "").replace(/\s+/g, " ").trim();
      button.setAttribute("data-anchor", path[i].id);
      button.addEventListener("click", function (event) {
        scrollToHeading(event.currentTarget.getAttribute("data-anchor"));
      });
      bar.appendChild(button);
    }
  }

  var scheduled = false;
  function schedule() {
    if (scheduled) {
      return;
    }
    scheduled = true;
    window.requestAnimationFrame(function () {
      scheduled = false;
      render();
    });
  }

  document.addEventListener("scroll", schedule, true);
  window.addEventListener("resize", schedule);
  schedule();
})();
