/* Markdown Viewer i18n helper for WebEngine pages.
   Python injects this file plus a configure() payload (language + strings). */
(function (global) {
  "use strict";

  var state = {
    lang: "zh-TW",
    vditorLang: "zh_TW",
    strings: {},
  };

  function configure(payload) {
    if (!payload || typeof payload !== "object") {
      return api;
    }
    if (typeof payload.lang === "string" && payload.lang) {
      state.lang = payload.lang;
    }
    if (typeof payload.vditorLang === "string" && payload.vditorLang) {
      state.vditorLang = payload.vditorLang;
    }
    if (payload.strings && typeof payload.strings === "object") {
      state.strings = payload.strings;
    }
    return api;
  }

  function t(key, vars) {
    var text = Object.prototype.hasOwnProperty.call(state.strings, key)
      ? state.strings[key]
      : key;
    if (vars && typeof vars === "object") {
      text = String(text).replace(
        /\{([A-Za-z_][A-Za-z0-9_]*)\}/g,
        function (_match, name) {
          return Object.prototype.hasOwnProperty.call(vars, name)
            ? String(vars[name])
            : "{" + name + "}";
        }
      );
    }
    return text;
  }

  var api = {
    configure: configure,
    t: t,
    language: function () {
      return state.lang;
    },
    vditorLanguage: function () {
      return state.vditorLang;
    },
    strings: function () {
      return state.strings;
    },
  };

  global.MarkdownViewerI18n = api;
})(typeof window !== "undefined" ? window : this);
