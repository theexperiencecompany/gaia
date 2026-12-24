/** Every look that shipped wrong once. screens.mjs puts each back on a real page and must catch it. */
// Styles go on through the CSSOM: the production build's CSP drops a style attribute written as HTML.
const inside = (host, html) => `(() => { const h = document.querySelector(${JSON.stringify(host)}); if (!h) return false; const d = document.createElement("div"); d.setAttribute("data-planted", ""); d.style.cssText = "position:absolute;left:20px;top:120px;z-index:99"; d.innerHTML = ${JSON.stringify(html)}; for (const e of d.querySelectorAll("[data-style]")) e.style.cssText = e.dataset.style; if (getComputedStyle(h).position === "static") h.style.position = "relative"; h.appendChild(d); })()`;
const SIDEBAR = ".bg-sidebar";
const BOX = "width:200px;height:80px;border-radius:12px";

export const PLANTED = [
  { name: "a sidebar card in the sidebar's own shade", rule: "a box is the shade of what it sits on", page: "/c", plant: inside(SIDEBAR, `<div class="planted" data-style="${BOX};background:light-dark(#f7f6f4,#18181b)"></div>`) },
  { name: "a white button on the white page", rule: "a box is the shade of what it sits on", page: "/c", themes: ["light"], plant: inside("main", `<button class="planted" data-style="${BOX};background:#fff">planted</button>`) },
  { name: "a button filled like its card", rule: "a box is the shade of what it sits on", page: "/c", plant: inside("main", `<div class="bg-card" data-style="padding:30px;border-radius:16px"><button class="planted" data-style="width:120px;height:32px;border-radius:8px;background:light-dark(#f7f6f4,#27272a)">planted</button></div>`) },
  { name: "a footer painted with its sidebar's role", rule: "a strip repeats its parent's fill", page: "/c", plant: inside(SIDEBAR, `<div class="planted bg-sidebar" data-style="width:200px;height:60px"></div>`) },
  { name: "a fifth grey", rule: "a grey outside the approved few", page: "/c", plant: inside("main", `<div class="planted" data-style="${BOX};background:light-dark(#e2e2df,#707076)"></div>`) },
  { name: "a settings menu darker than the sidebar", rule: "a menu or pop-up is not the sheet colour", page: "/c", themes: ["light"], plant: inside("main", `<div class="planted popover" data-style="${BOX};background:#ece9e5"></div>`) },
  { name: "a menu with a shadow", rule: "a shadow", page: "/c", plant: inside("main", `<div class="planted" data-style="${BOX};box-shadow:0 8px 24px rgb(0 0 0 / .2)"></div>`) },
  { name: "a faded icon", rule: "a faded icon", page: "/c", plant: inside("main", `<button aria-label="planted" data-style="opacity:.6"><svg class="planted" width="20" height="20"><rect width="20" height="20" fill="currentColor"/></svg></button>`) },
  { name: "a sign-out icon as dull as its word", rule: "an icon wears the word's darker shade", page: "/c", themes: ["light"], plant: inside("main", `<svg class="planted" width="20" height="20" data-style="color:var(--text-color-danger)"><rect width="20" height="20" fill="currentColor"/></svg>`) },
  { name: "a menu button whose icon went away", rule: "a control with nothing visible in it", page: "/c", plant: inside("main", `<button aria-label="planted" class="planted" data-style="width:32px;height:32px;background:light-dark(#dbd7d0,#3f3f46)"><svg width="16" height="16" data-style="opacity:0"><rect width="16" height="16"/></svg></button>`) },
  { name: "chart bars whose colour was never defined", rule: "a chart mark is hard to see", page: "/c", themes: ["dark"], plant: inside("main", `<svg class="recharts-surface" width="200" height="80"><rect class="planted" x="20" y="10" width="40" height="60"/></svg>`) },
  { name: "white words on the white page", rule: "text is hard to read", page: "/c", themes: ["light"], plant: inside("main", `<p class="planted" data-style="color:#fff;background:#fff">planted words</p>`) },
  { name: "black words on the dark page", rule: "text is hard to read", page: "/c", themes: ["dark"], plant: inside("main", `<p class="planted" data-style="color:#222">planted words</p>`) },
];
