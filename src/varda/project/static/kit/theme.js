// Light, dark or as the computer is set. Made by termloom's scripts/design_kit.py: don't edit.
// Load it in the head, after the stylesheets. The choice is kept under one name, so on one address
// (organisation.github.io) the vocabulary's website and the data's have the same theme.
(function () {
  var root = document.documentElement, dark = [], locked = false;
  root.classList.add("js");
  for (var i = 0; i < document.styleSheets.length; i++) {
    var sheet = document.styleSheets[i], rules;
    try { rules = sheet.cssRules; } catch (e) { locked = locked || /(tokens|style|site|editor)\.css/.test(sheet.href); continue; }
    for (var j = 0; j < rules.length; j++) {
      var m = rules[j].media;
      if (m && /prefers-color-scheme:\s*dark/.test(m.mediaText)) dark.push([m, m.mediaText]);
    }
  }
  function apply() {
    var t;
    try { t = localStorage.getItem("termloom-theme"); } catch (e) {}
    if (locked || (t !== "light" && t !== "dark")) t = "";
    dark.forEach(function (d) { d[0].mediaText = t ? (t === "dark" ? "all" : "not all") : d[1]; });
    if (t) root.setAttribute("data-theme", t); else root.removeAttribute("data-theme");
    root.style.colorScheme = t;
    return t;
  }
  window.termloomTheme = function (theme) {
    if (theme === undefined) return apply();
    try { if (theme) localStorage.setItem("termloom-theme", theme); else localStorage.removeItem("termloom-theme"); } catch (e) {}
    theme = apply();
    dispatchEvent(new Event("termloom-theme"));
    return theme;
  };
  window.termloomTheme.locked = locked; /* pages opened from a file: the browser keeps their rules from scripts */
  addEventListener("storage", function (e) {
    if (e.key === "termloom-theme") { apply(); dispatchEvent(new Event("termloom-theme")); }
  });
  apply();
})();
addEventListener("DOMContentLoaded", () => {
  // ---- theme: light, dark or as the computer is set (base.html's script applies it) ----------------------
  const themeSwitch = document.querySelector(".theme-switch");
  if (themeSwitch) {
    if (!window.termloomTheme || window.termloomTheme.locked) themeSwitch.hidden = true;
    else {
      const show = () => {
        const t = window.termloomTheme();
        themeSwitch.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.themeChoice === t)));
      };
      themeSwitch.addEventListener("click", (e) => {
        const b = e.target.closest("button");
        if (b) window.termloomTheme(b.dataset.themeChoice);
      });
      addEventListener("termloom-theme", show);
      show();
    }
  }

  // The top bar's theme button: System, Light, Dark in turn (the footer has all three side by side).
  const toggle = document.querySelector(".theme-toggle");
  if (toggle && window.termloomTheme && !window.termloomTheme.locked) {
    const ORDER = ["", "light", "dark"], NAMES = { "": "System", light: "Light", dark: "Dark" };
    const show = () => {
      const t = window.termloomTheme();
      const next = ORDER[(ORDER.indexOf(t) + 1) % ORDER.length];
      toggle.dataset.themeNow = t;
      toggle.title = `Theme: ${NAMES[t]}. Switch to ${NAMES[next]}`;
    };
    toggle.hidden = false;
    toggle.addEventListener("click", () => window.termloomTheme(ORDER[(ORDER.indexOf(window.termloomTheme()) + 1) % ORDER.length]));
    addEventListener("termloom-theme", show);
    show();
  }
});
