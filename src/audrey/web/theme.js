// Header: the page links (overview and one page per plant area) and the theme. Theme: light or dark, applied before the page paints (this file loads in <head>, not deferred). The first
// visit follows the system; the switch it adds to every page's header remembers a choice per browser.
// Pages that draw with the palette (the 3D scenes) listen for the "themechange" event and recolour.
(function () {
  var KEY = "audrey-theme", root = document.documentElement, saved = null, dark = null;
  try { saved = localStorage.getItem(KEY); } catch (e) {}
  if (saved === "night") saved = "dark"; else if (saved && saved !== "dark" && saved !== "light") saved = saved === "auto" ? null : "light";   // older names
  try { dark = matchMedia("(prefers-color-scheme: dark)"); } catch (e) {}
  root.dataset.theme = saved || (dark && dark.matches ? "dark" : "light");

  var SUN = '<svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="3" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M8 1.5v1.6M8 12.9v1.6M1.5 8h1.6M12.9 8h1.6M3.4 3.4l1.1 1.1M11.5 11.5l1.1 1.1M3.4 12.6l1.1-1.1M11.5 4.5l1.1-1.1" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>';
  var MOON = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M13.2 9.6A5.6 5.6 0 0 1 6.4 2.8a5.6 5.6 0 1 0 6.8 6.8z" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/></svg>';
  var PAGES = [["/overview", "Overview", "grid"], ["/twin/line-1", "Line 1", "bike"], ["/twin/line-2", "Line 2", "gear"], ["/twin/moulding", "Moulding shop", "press"],
    ["/twin/pump-house", "Pump house", "pump"], ["/twin/tank", "Effluent tank", "tank"], ["/twin/dock", "Dock and stores", "truck"],
    ["/twin/office", "Office", "office"]];
  // One icon set for every page: 16px, 1.5px round strokes, drawn here so the header can use them before any module loads.
  // common.js `icon(name)` and any element with data-ic="name" draw from it.
  var S = function (d) { return '<g fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">' + d + "</g>"; };
  var IC = window.audreyIcons = {
    grid: S('<rect x="2.5" y="2.5" width="4.5" height="4.5" rx="1"/><rect x="9" y="2.5" width="4.5" height="4.5" rx="1"/><rect x="2.5" y="9" width="4.5" height="4.5" rx="1"/><rect x="9" y="9" width="4.5" height="4.5" rx="1"/>'),
    bike: S('<circle cx="3.8" cy="10.7" r="2.3"/><circle cx="12.2" cy="10.7" r="2.3"/><path d="M3.8 10.7 6.6 5.8h3.2l2.4 4.9M6.6 5.8l2.6 4.9M9.6 3.8h1.8"/>'),
    gear: S('<circle cx="8" cy="8" r="2.2"/><path d="M8 2.3v1.9M8 11.8v1.9M2.3 8h1.9M11.8 8h1.9M4 4l1.3 1.3M10.7 10.7 12 12M4 12l1.3-1.3M10.7 5.3 12 4"/>'),
    press: S('<path d="M2.5 13.5h11M4.5 13.5V8.7h7v4.8M6 8.7V5.5h4v3.2M8 2.5v3M5.5 2.5h5"/>'),
    pump: S('<circle cx="7" cy="9.5" r="3.7"/><path d="M7 5.8V3h5.5M7 9.5l2.2-1.6M2.5 13.5h9"/>'),
    tank: S('<ellipse cx="8" cy="4.3" rx="4.6" ry="1.8"/><path d="M3.4 4.3v7.4c0 1 2 1.8 4.6 1.8s4.6-.8 4.6-1.8V4.3M3.4 8c0 1 2 1.8 4.6 1.8s4.6-.8 4.6-1.8"/>'),
    truck: S('<path d="M1.5 4h8v6.7h-8zM9.5 6.2h2.9l2.1 2.3v2.2h-5"/><circle cx="4.5" cy="11.6" r="1.4"/><circle cx="11.7" cy="11.6" r="1.4"/>'),
    approve: S('<path d="M8 2 12.5 3.8v3.6c0 3-2 5-4.5 6.3-2.5-1.3-4.5-3.3-4.5-6.300V3.800z"/><path d="M6 7.900l1.5 1.5 2.7-2.9"/>'),
    mic: S('<path d="M8 2.500a2 2 0 0 1 2 2v3.500a2 2 0 0 1-4 0V4.500a2 2 0 0 1 2-2zM4.5 7.500a3.5 3.5 0 0 0 7 0M8 11v2.5"/>'),
    clock: S('<circle cx="8" cy="8" r="5.6"/><path d="M8 4.900v3.300l2.1 1.3"/>'),
    users: S('<circle cx="6" cy="5.3" r="2.3"/><path d="M2 13.200c.300-2.2 1.9-3.6 4-3.600s3.7 1.4 4 3.600M10.6 3.400a2.1 2.1 0 0 1 0 3.900M11.7 9.900c1.3.5 2.1 1.6 2.3 3.3"/>'),
    speech: S('<path d="M2.5 4.500A1.5 1.5 0 0 1 4 3h8a1.5 1.5 0 0 1 1.5 1.500v5A1.5 1.5 0 0 1 12 11H7.600l-3.1 2.500V11H4a1.5 1.5 0 0 1-1.5-1.500z"/>'),
    wave: S('<path d="M3 7v2M5.5 5v6M8 3v10M10.5 5.500v5M13 7v2"/>'),
    hourglass: S('<path d="M4.5 2.500h7M4.5 13.500h7M5.3 2.500c0 3.2 5.4 3.3 5.4 5.500s-5.4 2.3-5.4 5.500M10.7 2.500c0 3.2-5.4 3.3-5.4 5.500s5.4 2.3 5.4 5.5"/>'),
    clipboard: S('<path d="M5.5 3.500h-1a1 1 0 0 0-1 1v8a1 1 0 0 0 1 1h7a1 1 0 0 0 1-1v-8a1 1 0 0 0-1-1h-1"/><rect x="6" y="2.3" width="4" height="2.4" rx=".8"/><path d="M5.9 9.200l1.5 1.5 2.8-3"/>'),
    eye: S('<path d="M1.8 8s2.3-4.2 6.2-4.200S14.2 8 14.2 8s-2.3 4.2-6.2 4.200S1.8 8 1.8 8z"/><circle cx="8" cy="8" r="1.9"/>'),
    bell: S('<path d="M4 10.800V7.400a4 4 0 0 1 8 0v3.400l1 1.500H3zM6.7 13.700a1.4 1.4 0 0 0 2.6 0"/>'),
    lock: S('<rect x="3.5" y="7" width="9" height="6.5" rx="1.5"/><path d="M5.5 7V5.2a2.5 2.5 0 0 1 5 0V7M8 9.6v1.5"/>'),
    gauge: S('<path d="M2.6 11.5a5.8 5.8 0 1 1 10.8 0M8 9.5l2.6-3.2"/><circle cx="8" cy="9.5" r=".9"/>'),
    box: S('<path d="M2.5 5.2 8 2.5l5.5 2.7v5.6L8 13.500l-5.5-2.700zM2.5 5.2 8 8l5.5-2.800M8 8v5.5"/>'),
    play: '<path d="M5 3.5v9l7.5-4.5z" fill="currentColor"/>',
    office: S('<rect x="2.5" y="5" width="11" height="8.5" rx="1"/><path d="M6 5V3.5a1 1 0 0 1 1-1h2a1 1 0 0 1 1 1V5M2.5 8.8h11M8 8v1.6"/>'),
    stop: S('<path d="M5.6 2.500h4.800l3.1 3.100v4.800l-3.1 3.100H5.600l-3.1-3.100V5.600z"/><path d="M8 5.400v3.300M8 10.900h.01"/>'),
    camera: S('<path d="M2.5 5.5a1 1 0 0 1 1-1h1.8l1-1.500h3.400l1 1.500h1.800a1 1 0 0 1 1 1v6a1 1 0 0 1-1 1h-9a1 1 0 0 1-1-1z"/><circle cx="8" cy="8.300" r="2.200"/>'),
  };
  var svg = function (name) { return '<svg class="ic" viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" focusable="false">' + (IC[name] || "") + "</svg>"; };
  var btn = null;
  function paint() {
    if (!btn) return; var isDark = root.dataset.theme === "dark";
    btn.innerHTML = isDark ? SUN : MOON; btn.setAttribute("aria-label", isDark ? "Switch to the light theme" : "Switch to the dark theme"); btn.title = isDark ? "Light theme" : "Dark theme";
  }
  function apply(t, keep) {
    root.dataset.theme = t; if (keep) { saved = t; try { localStorage.setItem(KEY, t); } catch (e) {} }
    paint(); document.dispatchEvent(new CustomEvent("themechange", { detail: { theme: t } }));
  }
  window.audreyTheme = { get: function () { return root.dataset.theme; }, set: function (t) { apply(t === "dark" ? "dark" : "light", true); } };
  // until someone chooses, keep following the system
  try { dark.addEventListener("change", function () { if (!saved) apply(dark.matches ? "dark" : "light"); }); } catch (e) {}

  document.addEventListener("DOMContentLoaded", function () {
    var header = document.querySelector("body > header");
    if (!header || header.querySelector(".theme")) return;
    // the pages are the overview and one per plant area; approving, talking and the timeline live inside each area page
    var nav = header.querySelector("nav");
    if (nav) {
      Array.prototype.slice.call(nav.querySelectorAll("a")).forEach(function (a) { a.remove(); });
      var here = location.pathname.replace(/\/$/, "");
      PAGES.slice().reverse().forEach(function (p) {
        var a = document.createElement("a"); a.href = p[0]; a.innerHTML = svg(p[2]); a.append(p[1]); a.title = p[1];   // the name shows on hover where only the icon fits
        if (here === p[0]) a.setAttribute("aria-current", "page");
        nav.prepend(a);
      });
    }
    // headings, tabs and labels marked data-ic="name" get their icon
    Array.prototype.slice.call(document.querySelectorAll("[data-ic]")).forEach(function (e) { e.insertAdjacentHTML("afterbegin", svg(e.dataset.ic)); });
    // the right end of the header: page tools (the ERPNext link, added by common.js when connected) and the theme switch
    var tools = document.createElement("div"); tools.className = "tools";
    btn = document.createElement("button"); btn.type = "button"; btn.className = "theme ghost";
    btn.addEventListener("click", function () { apply(root.dataset.theme === "dark" ? "light" : "dark", true); });
    paint(); tools.append(btn); header.append(tools);
  });
})();
