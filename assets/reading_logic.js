/* Pure helpers for preview reading features. No DOM, so tests and the page share one implementation. */
(function (root) {
  if (!root || root.MarkdownViewerReading) return;

  var api = (function () {
    "use strict";

    var ZOOM_MIN = 0.25;
    var ZOOM_MAX = 8;
    var ZOOM_STEP = 1.12;
    var COLLAPSE_LINE_THRESHOLD = 24;
    var CODE_PREFS_KEY = "markdown-viewer:code-block-prefs";
    var RULER_PREFS_KEY = "markdown-viewer:reading-ruler";
    var HOVER_HIDE_MS = 220;
    var NAMED = {
      amp: "&", lt: "<", gt: ">", quot: "\"", apos: "'", colon: ":",
      tab: "\t", newline: "\n", nbsp: " "
    };
    var HTML_ALLOWED = {
      a: 1, abbr: 1, b: 1, blockquote: 1, br: 1, code: 1, dd: 1, del: 1, div: 1,
      dl: 1, dt: 1, em: 1, h1: 1, h2: 1, h3: 1, h4: 1, h5: 1, h6: 1, hr: 1, i: 1,
      img: 1, kbd: 1, li: 1, mark: 1, ol: 1, p: 1, pre: 1, s: 1, samp: 1, small: 1,
      span: 1, strong: 1, sub: 1, sup: 1, table: 1, tbody: 1, td: 1, tfoot: 1,
      th: 1, thead: 1, tr: 1, u: 1, ul: 1, wbr: 1
    };
    var HTML_VOID = {br: 1, hr: 1, img: 1, wbr: 1};
    var SVG_ALLOWED = {
      svg: 1, g: 1, path: 1, rect: 1, circle: 1, ellipse: 1, line: 1, polyline: 1,
      polygon: 1, text: 1, tspan: 1, title: 1, desc: 1, defs: 1, marker: 1, use: 1,
      lineargradient: 1, radialgradient: 1, stop: 1, clippath: 1, mask: 1, pattern: 1,
      image: 1, symbol: 1, switch: 1, textpath: 1, filter: 1, feblend: 1,
      fecolormatrix: 1, fecomponenttransfer: 1, fecomposite: 1, feconvolvematrix: 1,
      fediffuselighting: 1, fedisplacementmap: 1, feflood: 1, fefunca: 1, fefuncb: 1,
      fefuncg: 1, fefuncr: 1, fegaussianblur: 1, feimage: 1, femerge: 1, femergenode: 1,
      femorphology: 1, feoffset: 1, fespecularlighting: 1, fetile: 1, feturbulence: 1,
      foreignobject: 1
    };
    var SVG_VOID = {path: 1, rect: 1, circle: 1, ellipse: 1, line: 1, polyline: 1,
      polygon: 1, stop: 1, use: 1, image: 1};
    var RAW_DROP = {
      script: 1, style: 1, iframe: 1, object: 1, noscript: 1, template: 1,
      textarea: 1, title: 1, svg: 1, math: 1, foreignobject: 1, noframes: 1,
      xmp: 1, form: 1, video: 1, audio: 1, canvas: 1, applet: 1, frame: 1, frameset: 1
    };
    var VOID_DROP = {link: 1, meta: 1, base: 1, source: 1, track: 1, param: 1, embed: 1};

    function fromCode(code) {
      if (code > 0xFFFF) {
        code -= 0x10000;
        return String.fromCharCode(0xD800 + (code >> 10), 0xDC00 + (code & 0x3FF));
      }
      return String.fromCharCode(code);
    }

    function decodeEntities(value) {
      var text = String(value == null ? "" : value);
      var pass, next;
      for (pass = 0; pass < 3; pass++) {
        next = text.replace(/&(#x[0-9a-f]+|#[0-9]+|[a-z][a-z0-9]+);/gi, function (_all, body) {
          var lower = body.toLowerCase();
          var hex, code;
          if (lower.charAt(0) === "#") {
            hex = lower.charAt(1) === "x";
            code = parseInt(hex ? lower.slice(2) : lower.slice(1), hex ? 16 : 10);
            if (!isFinite(code) || code <= 0 || code > 0x10FFFF || (code >= 0xD800 && code <= 0xDFFF)) return "";
            return fromCode(code);
          }
          return Object.prototype.hasOwnProperty.call(NAMED, lower) ? NAMED[lower] : "&" + body + ";";
        });
        if (next === text) break;
        text = next;
      }
      return text;
    }

    function escapeText(value) {
      return decodeEntities(value).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
    }

    function escapeAttr(value) {
      return String(value).replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
    }

    function isSpace(ch) {
      return ch === " " || ch === "\t" || ch === "\n" || ch === "\r" || ch === "\f";
    }

    function isNameChar(ch) {
      return !!ch && !isSpace(ch) && ch !== ">" && ch !== "/" && ch !== "=" && ch !== "<";
    }

    function normalizeUrl(value) {
      return decodeEntities(value).replace(/[\u0000-\u001F\u007F]/g, "").replace(/^\s+|\s+$/g, "");
    }

    function safeUrl(value) {
      var url = normalizeUrl(value);
      var lower, dataOk;
      if (!url) return "";
      lower = url.toLowerCase();
      if (lower.indexOf("javascript:") === 0 || lower.indexOf("vbscript:") === 0) return "";
      if (lower.indexOf("data:") === 0) {
        dataOk = /^data:image\/(?:png|gif|webp|jpe?g)(?:;charset=[^;,]+)?;base64,[a-z0-9+/=\s]+$/i.test(url);
        return dataOk ? url : "";
      }
      if (url.charAt(0) === "#") return /^#[A-Za-z0-9_:.\-]+$/.test(url) ? url : "";
      if (/^https?:\/\//i.test(url)) return url;
      if (/^mailto:[^\s<>"]+$/i.test(url)) return url;
      if (/^[a-z][a-z0-9+.\-]*:/i.test(url)) return "";
      if (url.indexOf("//") === 0 || url.indexOf("\\\\") === 0 || url.indexOf("\\") >= 0) return "";
      return url;
    }

    function sanitizeCss(value) {
      var css = String(value == null ? "" : value);
      if (!css) return "";
      if (/javascript\s*:|expression\s*\(|-moz-binding|behavior\s*:|@import|<|>|url\s*\(/i.test(css)) return "";
      return css;
    }

    function parseTag(html, start) {
      var i = start + 1;
      var closing = false;
      var nameStart, name, attrs, attr, aStart, value, quote, vStart, uStart, gt;
      if (html.charAt(i) === "/") {
        closing = true;
        i++;
      }
      while (isSpace(html.charAt(i))) i++;
      nameStart = i;
      while (i < html.length && isNameChar(html.charAt(i))) i++;
      if (i === nameStart) return null;
      name = html.slice(nameStart, i).toLowerCase();
      attrs = [];
      if (closing) {
        gt = html.indexOf(">", i);
        return {name: name, closing: true, selfClosing: false, attrs: attrs, end: gt < 0 ? html.length : gt + 1};
      }
      while (i < html.length) {
        while (isSpace(html.charAt(i))) i++;
        if (i >= html.length) break;
        if (html.charAt(i) === ">") {
          i++;
          break;
        }
        if (html.charAt(i) === "/" && html.charAt(i + 1) === ">") {
          return {name: name, closing: false, selfClosing: true, attrs: attrs, end: i + 2};
        }
        if (html.charAt(i) === "/") {
          i++;
          continue;
        }
        aStart = i;
        while (i < html.length && isNameChar(html.charAt(i))) i++;
        attr = html.slice(aStart, i).toLowerCase();
        while (isSpace(html.charAt(i))) i++;
        value = "";
        if (html.charAt(i) === "=") {
          i++;
          while (isSpace(html.charAt(i))) i++;
          if (html.charAt(i) === "\"" || html.charAt(i) === "'") {
            quote = html.charAt(i);
            i++;
            vStart = i;
            while (i < html.length && html.charAt(i) !== quote) i++;
            value = html.slice(vStart, i);
            if (html.charAt(i) === quote) i++;
          } else {
            uStart = i;
            while (i < html.length && !isSpace(html.charAt(i)) && html.charAt(i) !== ">") i++;
            value = html.slice(uStart, i);
          }
        }
        if (attr) attrs.push({name: attr, value: value});
      }
      return {name: name, closing: false, selfClosing: false, attrs: attrs, end: i};
    }

    function isBoundary(html, index) {
      var ch;
      if (index >= html.length) return true;
      ch = html.charAt(index);
      return ch === ">" || ch === "/" || isSpace(ch);
    }

    function readUntilClose(html, start, tag) {
      var lower = html.toLowerCase();
      var openToken = "<" + tag;
      var closeToken = "</" + tag;
      var depth = 1;
      var i = start;
      var nextClose, nextOpen, gt;
      while (i < html.length && depth > 0) {
        nextClose = lower.indexOf(closeToken, i);
        if (nextClose < 0) return {html: html.slice(start), end: html.length};
        nextOpen = lower.indexOf(openToken, i);
        if (nextOpen >= 0 && nextOpen < nextClose) {
          if (isBoundary(html, nextOpen + openToken.length)) depth++;
          i = nextOpen + openToken.length;
          continue;
        }
        if (isBoundary(html, nextClose + closeToken.length)) {
          depth--;
          if (depth === 0) {
            gt = html.indexOf(">", nextClose);
            return {html: html.slice(start, nextClose), end: gt < 0 ? html.length : gt + 1};
          }
        }
        i = nextClose + closeToken.length;
      }
      return {html: html.slice(start), end: html.length};
    }

    function safeAttr(tag, name, value, svgMode) {
      var url, css, text;
      name = String(name || "").toLowerCase();
      if (!name || name.indexOf("on") === 0) return null;
      if (name === "srcset" || name === "id" || name === "class" || name.indexOf("xmlns") === 0) return null;
      if (name === "style") {
        if (!svgMode) return null;
        css = sanitizeCss(decodeEntities(value));
        return css ? {name: "style", value: css} : null;
      }
      if (name === "href" || name === "src" || name === "xlink:href" || name === "action" ||
          name === "formaction" || name === "poster" || name === "data") {
        // <use> may only point at an in-document fragment. External, relative,
        // data:, and file: references can pull in another document.
        if (svgMode && tag === "use" && (name === "href" || name === "xlink:href")) {
          url = normalizeUrl(value);
          if (!/^#[A-Za-z0-9_:.\-]+$/.test(url)) return null;
          return {name: "href", value: url};
        }
        url = safeUrl(value);
        if (!url) return null;
        if (!svgMode && tag === "img" && name !== "src") return null;
        if (!svgMode && tag === "a" && name !== "href") return null;
        if (!svgMode && tag !== "img" && tag !== "a") return null;
        return {name: name === "xlink:href" ? "href" : name, value: url};
      }
      if (!svgMode && (tag === "td" || tag === "th") && (name === "colspan" || name === "rowspan")) {
        return /^[1-9][0-9]{0,2}$/.test(String(value)) ? {name: name, value: String(value)} : null;
      }
      if (!svgMode && tag === "ol" && name === "start") {
        return /^-?[0-9]{1,4}$/.test(String(value)) ? {name: name, value: String(value)} : null;
      }
      if (name === "alt" || name === "title") {
        text = decodeEntities(value).replace(/[\u0000-\u001F\u007F]/g, "");
        return {name: name, value: text};
      }
      if (svgMode && /^(?:d|fill|stroke|cx|cy|r|rx|ry|x|y|x1|y1|x2|y2|xlink:href|viewbox|points|transform|offset|stop-color|stop-opacity|stroke-width|stroke-linecap|stroke-linejoin|font-size|font-family|text-anchor|dominant-baseline|marker-end|marker-start|opacity|fill-opacity|stroke-opacity|cx|width|height|preserveaspectratio|gradientunits|gradienttransform|offset|patternunits|clip-path|mask|filter|stddeviation|in|in2|result|mode|type|values|operator|k1|k2|k3|k4|dx|dy|dur|repeatcount|attributename|from|to|begin)$/.test(name)) {
        text = decodeEntities(value).replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F]/g, "");
        if (/javascript\s*:|expression\s*\(/i.test(text)) return null;
        if (name === "href" || name === "xlink:href") return null;
        return {name: name, value: text};
      }
      return null;
    }

    function renderOpen(tag, attrs, svgMode) {
      var parts = ["<" + tag];
      var i, safe;
      for (i = 0; i < attrs.length; i++) {
        safe = safeAttr(tag, attrs[i].name, attrs[i].value, svgMode);
        if (!safe) continue;
        parts.push(" " + safe.name + "=\"" + escapeAttr(safe.value) + "\"");
      }
      parts.push(">");
      return parts.join("");
    }

    function inDrop(stack) {
      var i;
      for (i = 0; i < stack.length; i++) if (stack[i].drop) return true;
      return false;
    }

    function sanitizeMarkup(input, svgMode) {
      var html = String(input == null ? "" : input);
      var i = 0;
      var out = [];
      var stack = [];
      var allowed = svgMode ? SVG_ALLOWED : HTML_ALLOWED;
      var voids = svgMode ? SVG_VOID : HTML_VOID;
      var parsed, name, dropped, raw, chunk, selfClose, emit, frame, s;
      while (i < html.length) {
        if (html.charAt(i) !== "<") {
          var next = html.indexOf("<", i);
          if (next < 0) next = html.length;
          if (!inDrop(stack)) out.push(escapeText(html.slice(i, next)));
          i = next;
          continue;
        }
        if (html.substr(i, 4) === "<!--") {
          var comment = html.indexOf("-->", i + 4);
          i = comment < 0 ? html.length : comment + 3;
          continue;
        }
        if (html.substr(i, 9).toLowerCase() === "<![cdata[") {
          var cdata = html.toLowerCase().indexOf("]]>", i + 9);
          i = cdata < 0 ? html.length : cdata + 3;
          continue;
        }
        if (html.substr(i, 2) === "<!" || html.substr(i, 2) === "<?") {
          var decl = html.indexOf(">", i + 2);
          i = decl < 0 ? html.length : decl + 1;
          continue;
        }
        parsed = parseTag(html, i);
        if (!parsed || parsed.end <= i) {
          if (!inDrop(stack)) out.push("&lt;");
          i++;
          continue;
        }
        name = parsed.name;
        if (parsed.closing) {
          var foundAt = -1;
          i = parsed.end;
          for (s = stack.length - 1; s >= 0; s--) {
            if (stack[s].name === name) {
              foundAt = s;
              break;
            }
          }
          if (foundAt < 0) continue;
          frame = stack[foundAt];
          stack.length = foundAt;
          if (frame.emit && !inDrop(stack)) out.push("</" + name + ">");
          continue;
        }
        if ((!svgMode && RAW_DROP[name]) || name === "script" || (svgMode && name === "iframe")) {
          raw = readUntilClose(html, parsed.end, name);
          i = raw.end;
          continue;
        }
        if (!svgMode && VOID_DROP[name]) {
          i = parsed.end;
          continue;
        }
        if (svgMode && name === "style") {
          chunk = readUntilClose(html, parsed.end, "style");
          i = chunk.end;
          if (!inDrop(stack) && chunk.html.indexOf("<") < 0 && sanitizeCss(chunk.html)) {
            out.push("<style>");
            out.push(chunk.html);
            out.push("</style>");
          }
          continue;
        }
        if (svgMode && name === "foreignobject") {
          chunk = readUntilClose(html, parsed.end, "foreignobject");
          i = chunk.end;
          if (!inDrop(stack)) {
            out.push("<foreignObject>");
            out.push(sanitizeMarkup(chunk.html, false));
            out.push("</foreignObject>");
          }
          continue;
        }
        dropped = inDrop(stack);
        selfClose = parsed.selfClosing || !!voids[name];
        emit = !!allowed[name] && !dropped;
        if (!selfClose) stack.push({name: name, drop: false, emit: emit});
        i = parsed.end;
        if (emit) out.push(renderOpen(name, parsed.attrs, svgMode));
      }
      while (stack.length) {
        frame = stack.pop();
        if (frame.emit && !inDrop(stack)) out.push("</" + frame.name + ">");
      }
      return out.join("");
    }

    function finite(value, fallback) {
      var number = Number(value);
      return typeof number === "number" && isFinite(number) ? number : fallback;
    }

    function cloneView(view) {
      view = view || {};
      return {
        scale: finite(view.scale, 1),
        x: finite(view.x, 0),
        y: finite(view.y, 0),
        rotation: finite(view.rotation, 0)
      };
    }

    function createLightboxView() {
      return {scale: 1, x: 0, y: 0, rotation: 0};
    }

    function zoomByWheel(view, deltaY) {
      var current = cloneView(view);
      var delta = Number(deltaY);
      var steps, factor;
      if (typeof delta !== "number" || !isFinite(delta) || delta === 0) return current;
      steps = delta / 100;
      if (steps > 8) steps = 8;
      if (steps < -8) steps = -8;
      factor = Math.pow(ZOOM_STEP, -steps);
      current.scale = finite(current.scale * factor, 1);
      if (current.scale < ZOOM_MIN) current.scale = ZOOM_MIN;
      if (current.scale > ZOOM_MAX) current.scale = ZOOM_MAX;
      return current;
    }

    function panBy(view, dx, dy) {
      var current = cloneView(view);
      current.x += finite(dx, 0);
      current.y += finite(dy, 0);
      return current;
    }

    function rotateQuarter(view) {
      var current = cloneView(view);
      current.rotation = ((current.rotation + 90) % 360 + 360) % 360;
      return current;
    }

    function resetLightbox() {
      return createLightboxView();
    }

    function lightboxTransform(view) {
      var current = cloneView(view);
      return "translate(" + current.x + "px, " + current.y + "px) rotate(" + current.rotation + "deg) scale(" + current.scale + ")";
    }

    function defaultCodePrefs() {
      return {lineNumbers: false, wordWrap: false, collapseLong: true};
    }

    function normalizeCodePrefs(value) {
      var defaults = defaultCodePrefs();
      if (!value || typeof value !== "object") return defaults;
      return {
        lineNumbers: typeof value.lineNumbers === "boolean" ? value.lineNumbers : defaults.lineNumbers,
        wordWrap: typeof value.wordWrap === "boolean" ? value.wordWrap : defaults.wordWrap,
        collapseLong: typeof value.collapseLong === "boolean" ? value.collapseLong : defaults.collapseLong
      };
    }

    function memoryStorage(initial) {
      var data = {};
      var key;
      if (initial) {
        for (key in initial) {
          if (Object.prototype.hasOwnProperty.call(initial, key) && initial[key] != null) {
            data[key] = String(initial[key]);
          }
        }
      }
      return {
        getItem: function (name) {
          return Object.prototype.hasOwnProperty.call(data, name) ? data[name] : null;
        },
        setItem: function (name, value) {
          data[name] = String(value);
        }
      };
    }

    function loadCodePrefs(storage) {
      var raw;
      if (!storage || typeof storage.getItem !== "function") return defaultCodePrefs();
      try {
        raw = storage.getItem(CODE_PREFS_KEY);
      } catch (_error) {
        return defaultCodePrefs();
      }
      if (!raw) return defaultCodePrefs();
      try {
        return normalizeCodePrefs(JSON.parse(raw));
      } catch (_error) {
        return defaultCodePrefs();
      }
    }

    function saveCodePrefs(storage, prefs) {
      var normalized = normalizeCodePrefs(prefs);
      if (!storage || typeof storage.setItem !== "function") return false;
      try {
        storage.setItem(CODE_PREFS_KEY, JSON.stringify(normalized));
        return true;
      } catch (_error) {
        return false;
      }
    }

    function resolveCodePrefs(storage, host) {
      if (host && host.code && typeof host.code === "object") return normalizeCodePrefs(host.code);
      return loadCodePrefs(storage);
    }

    function lineCount(text) {
      var parts;
      text = String(text == null ? "" : text);
      if (!text) return 0;
      parts = text.split("\n");
      if (parts.length && parts[parts.length - 1] === "") parts.pop();
      return parts.length || 1;
    }

    function shouldCollapse(text, prefs) {
      return !!normalizeCodePrefs(prefs).collapseLong && lineCount(text) > COLLAPSE_LINE_THRESHOLD;
    }

    function codeSourceFromPre(text) {
      text = String(text == null ? "" : text).replace(/\u00a0/g, " ");
      if (text.length && text.charAt(text.length - 1) === "\n") text = text.slice(0, -1);
      return text;
    }

    function loadRulerEnabled(storage) {
      var raw;
      if (!storage || typeof storage.getItem !== "function") return false;
      try {
        raw = storage.getItem(RULER_PREFS_KEY);
      } catch (_error) {
        return false;
      }
      return raw === "1" || raw === "true";
    }

    function saveRulerEnabled(storage, enabled) {
      if (!storage || typeof storage.setItem !== "function") return false;
      try {
        storage.setItem(RULER_PREFS_KEY, enabled ? "1" : "0");
        return true;
      } catch (_error) {
        return false;
      }
    }

    function resolveRulerEnabled(storage, host) {
      if (host && typeof host.ruler === "boolean") return host.ruler;
      return loadRulerEnabled(storage);
    }

    function rulerGeometry(pointerY, lineHeight, viewportHeight) {
      var height = finite(lineHeight, 28);
      var viewport = finite(viewportHeight, 0);
      var y, top;
      if (height < 12) height = 12;
      if (height > 80) height = 80;
      y = finite(pointerY, 0);
      if (viewport < height) viewport = height;
      top = y - height / 2;
      if (top < 0) top = 0;
      if (top > viewport - height) top = viewport - height;
      return {top: top, height: height};
    }

    function stepRuler(top, direction, lineHeight, viewportHeight, height) {
      var band = finite(height, 0) || finite(lineHeight, 28) || 28;
      var delta = (Number(direction) < 0 ? -1 : 1) * (finite(lineHeight, band) || band);
      var center = finite(top, 0) + band / 2 + delta;
      return rulerGeometry(center, band, viewportHeight);
    }

    function footnoteTargetId(href) {
      var id;
      href = String(href == null ? "" : href);
      if (!href || href.charAt(0) !== "#") return "";
      id = href.slice(1);
      if (!id) return "";
      try {
        id = decodeURIComponent(id.replace(/\+/g, "%20"));
      } catch (_error) {
        return "";
      }
      if (!id || /[\s<>"'`]/.test(id)) return "";
      return id;
    }

    function shouldPreviewFootnote(href, targetInFootnotes, linkInFootnotes) {
      if (linkInFootnotes || !targetInFootnotes) return false;
      return !!footnoteTargetId(href);
    }

    function placeFloatingCard(anchor, card, viewport, margin) {
      var gap = finite(margin, 8);
      var left = finite(anchor && anchor.left, 0);
      var top = finite(anchor && anchor.bottom, 0) + gap;
      var width = finite(card && card.width, 0);
      var height = finite(card && card.height, 0);
      var viewWidth = finite(viewport && viewport.width, 0);
      var viewHeight = finite(viewport && viewport.height, 0);
      var above;
      if (top + height > viewHeight - gap) {
        above = finite(anchor && anchor.top, 0) - height - gap;
        top = above >= gap ? above : Math.max(gap, viewHeight - height - gap);
      }
      if (left + width > viewWidth - gap) left = viewWidth - width - gap;
      if (left < gap) left = gap;
      if (top < gap) top = gap;
      return {left: Math.round(left), top: Math.round(top)};
    }

    function diagramZoomEligible(state, hasSvg) {
      return state === "ready" && !!hasSvg;
    }

    function standaloneSvgEligible(viewBox, width, height) {
      var w, h;
      if (!viewBox || !String(viewBox).replace(/^\s+|\s+$/g, "")) return false;
      w = parseFloat(width);
      h = parseFloat(height);
      if (isFinite(w) && isFinite(h) && (w < 48 || h < 48)) return false;
      return true;
    }

    return {
      ZOOM_MIN: ZOOM_MIN,
      ZOOM_MAX: ZOOM_MAX,
      COLLAPSE_LINE_THRESHOLD: COLLAPSE_LINE_THRESHOLD,
      CODE_PREFS_KEY: CODE_PREFS_KEY,
      RULER_PREFS_KEY: RULER_PREFS_KEY,
      HOVER_HIDE_MS: HOVER_HIDE_MS,
      sanitizeHtml: function (html) { return sanitizeMarkup(html, false); },
      sanitizeSvgMarkup: function (html) { return sanitizeMarkup(html, true); },
      safeUrl: safeUrl,
      createLightboxView: createLightboxView,
      zoomByWheel: zoomByWheel,
      panBy: panBy,
      rotateQuarter: rotateQuarter,
      resetLightbox: resetLightbox,
      lightboxTransform: lightboxTransform,
      defaultCodePrefs: defaultCodePrefs,
      normalizeCodePrefs: normalizeCodePrefs,
      memoryStorage: memoryStorage,
      loadCodePrefs: loadCodePrefs,
      saveCodePrefs: saveCodePrefs,
      resolveCodePrefs: resolveCodePrefs,
      lineCount: lineCount,
      shouldCollapse: shouldCollapse,
      codeSourceFromPre: codeSourceFromPre,
      loadRulerEnabled: loadRulerEnabled,
      saveRulerEnabled: saveRulerEnabled,
      resolveRulerEnabled: resolveRulerEnabled,
      rulerGeometry: rulerGeometry,
      stepRuler: stepRuler,
      footnoteTargetId: footnoteTargetId,
      shouldPreviewFootnote: shouldPreviewFootnote,
      placeFloatingCard: placeFloatingCard,
      diagramZoomEligible: diagramZoomEligible,
      standaloneSvgEligible: standaloneSvgEligible
    };
  })();

  root.MarkdownViewerReading = api;
})(typeof window !== "undefined" ? window : (typeof globalThis !== "undefined" ? globalThis : this));
