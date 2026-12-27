/**
 * What a right screen looks like, in each theme on its own: dark is never the answer key for light.
 * collect() reads one rendered window in the page; judge() holds it, and its picture, to the rules.
 */

/** A box and what it sits on differ by at least this on one channel; dark's page and panel, the closest pair, by 7. */
const BOX_STEP = 4;
/** Dark's quietest ink is quieter than WCAG asks, and approved; light has no such ink. */
const READABLE = { light: { body: 4.5, large: 3 }, dark: { body: 2.2, large: 2.2 }, hovered: { body: 2.2, large: 2.2 } };
/** Above this spread between channels a fill is a colour; below it a grey, and greys are counted. */
const GREY_SPREAD = 13;
const GREY_MATCH = 3;
const GREY_MIN_AREA = 2500;
const MARK_CONTRAST = 1.5;
/** A control dims to 0.9 under the pointer, and further while it is pressed. */
const FULL_STRENGTH = 0.85;

const luminance = (rgb) => {
  const [r, g, b] = rgb.map((v) => (v / 255 <= 0.03928 ? v / 255 / 12.92 : ((v / 255 + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};
const contrast = (a, b) => {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
};
const apart = (a, b) => Math.max(...a.map((v, i) => Math.abs(v - b[i])));
const over = (top, under) => under.map((v, i) => top[i] * top[3] + v * (1 - top[3]));
const hex = (rgb) => `#${rgb.map((v) => Math.round(v).toString(16).padStart(2, "0")).join("")}`;

/** Runs in the page. Marks nothing and moves nothing, so both themes read the same document. */
export function collect(scopeSelector) {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 1;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  const seenColours = new Map();
  const rgba = (colour) => {
    if (!seenColours.has(colour)) {
      ctx.clearRect(0, 0, 1, 1);
      ctx.fillStyle = "#000";
      ctx.fillStyle = colour;
      ctx.fillRect(0, 0, 1, 1);
      const [r, g, b, a] = ctx.getImageData(0, 0, 1, 1).data;
      seenColours.set(colour, [r, g, b, a / 255]);
    }
    return seenColours.get(colour);
  };
  const SURFACE = [".bg-sidebar", ".bg-panel", ".bg-card", ".bg-inset", ".bg-raised", ".bg-pane", ".bg-glass", ".bg-sunken"];
  const FLOATING = ".popover,.dropdown__popover,.select__popover,.combo-box__popover,.modal__dialog";
  /** Keeps dark's colours in light: a photo, a black surface, and a navbar still clear over a photo hero (tokens.css). */
  const MEDIA = ".on-media,.bg-void,:root:has([data-photo-hero]) [data-nav-clear]";
  const IGNORED = "script,style,noscript,nextjs-portal,[data-theme-tweaker],[data-sileo-viewport],[data-replica]";
  const name = (el) => String(el.className?.baseVal ?? el.className).trim() || el.tagName.toLowerCase();
  const label = (el) => (el.getAttribute("aria-label") || el.innerText || el.getAttribute("placeholder") || "").replace(/\s+/g, " ").trim().slice(0, 40);
  const place = ({ left, top, right, bottom }) => ({ left, top, right, bottom });
  const faint = (el) => {
    let opacity = 1;
    for (let e = el; e; e = e.parentElement) opacity *= Number(getComputedStyle(e).opacity);
    return opacity;
  };
  /** The top and bottom of what `el` scrolls in: a line half under its edge shows only from there on. */
  const scrolledIn = (el) => {
    for (let e = el; e; e = e.parentElement) {
      if (!/auto|scroll/.test(getComputedStyle(e).overflowY)) continue;
      const { top, bottom } = e.getBoundingClientRect();
      return { top, bottom };
    }
    return { top: 0, bottom: innerHeight };
  };
  const reaches = (el, x, y) => {
    const hit = document.elementFromPoint(x, y);
    return Boolean(hit) && el.contains(hit);
  };

  const boxes = [];
  const icons = [];
  const shadows = [];
  const repeats = [];
  const empty = [];
  const scopes = scopeSelector ? [...document.querySelectorAll(scopeSelector)].filter((el) => el.getClientRects().length) : [document.body];
  const all = new Set(scopes.flatMap((scope) => [scope, ...scope.querySelectorAll("*")]));
  for (const el of all) {
    if (el.closest(IGNORED) || el.parentElement?.closest("svg")) continue;
    const rect = el.getBoundingClientRect();
    if (rect.width < 8 || rect.height < 8 || rect.bottom < 0 || rect.top > innerHeight || rect.right < 0 || rect.left > innerWidth) continue;
    if (!el.checkVisibility({ opacityProperty: true, visibilityProperty: true })) continue;
    const style = getComputedStyle(el);
    if (el.matches("button,[role=button]") && rgba(style.backgroundColor)[3] > 0.03 && style.backgroundImage === "none" && !el.innerText?.trim()) {
      const marks = [...el.querySelectorAll("svg,img,canvas,video,[style*=background]")];
      if (marks.length && !marks.some((m) => m.checkVisibility({ opacityProperty: true, visibilityProperty: true }))) empty.push({ cls: name(el), text: label(el), ...place(rect) });
    }
    const off = Boolean(el.closest(":disabled,[aria-disabled=true],[data-disabled=true]"));

    if (el.tagName === "svg") {
      const opacity = faint(el);
      // In a button an icon is the colour of its words; a sidebar row is a menu item, so its icon keeps the full one.
      const isWorded = Boolean(el.closest(".button:not(.gaia-nav-row)"));
      if (!off && rect.width <= 64) icons.push({ cls: name(el), text: label(el.closest("a,button,li,[role]") ?? el), ...place(rect), colour: rgba(style.color), opacity, isWorded, isPressed: Boolean(el.closest("[data-pressed=true]")) });
      continue;
    }

    for (const layer of style.boxShadow === "none" ? [] : style.boxShadow.split(/,(?![^(]*\))/)) {
      const colour = rgba(layer.match(/(?:rgba?|oklab|oklch|color|lab)\([^)]*\)|#\w+/)?.[0] ?? "transparent");
      const [, , blur] = [...layer.replace(/(?:rgba?|oklab|oklch|color|lab)\([^)]*\)/, "").matchAll(/-?[\d.]+px/g)].map((m) => Number.parseFloat(m[0]));
      if (colour[3] > 0.02 && !layer.includes("inset") && blur > 0) shadows.push({ cls: name(el), text: label(el), on: Boolean(el.closest(".on-media")) });
    }

    const fill = rgba(style.backgroundColor);
    if (fill[3] < 0.03 || style.backgroundImage !== "none" || style.backgroundClip === "text") continue;
    const surface = SURFACE.find((s) => el.matches(s));
    const holder = surface && el.parentElement?.closest(SURFACE.join(","));
    const round = Number.parseFloat(style.borderTopLeftRadius) >= 4 || Number.parseFloat(style.borderBottomLeftRadius) >= 4;
    if (holder?.matches(surface) && !round) repeats.push({ cls: name(el), text: label(el), role: surface.slice(1) });
    if (rect.width < 40 || rect.height < 20) continue;
    // Points just inside and just outside each edge that show this box and what is really behind it.
    const at = [];
    for (const f of [0.3, 0.5, 0.7]) {
      const x = rect.left + rect.width * f;
      const y = rect.top + rect.height * f;
      for (const [ix, iy, ox, oy] of [[x, rect.top + 3, x, rect.top - 4], [x, rect.bottom - 3, x, rect.bottom + 4], [rect.left + 3, y, rect.left - 4, y], [rect.right - 3, y, rect.right + 4, y]]) {
        const outside = document.elementFromPoint(ox, oy);
        const [nx, ny] = [ix + (ox - ix) * 0.7, iy + (oy - iy) * 0.7];
        if (reaches(el, ix, iy) && outside && !el.contains(outside)) at.push([ix, iy, ox, oy, nx, ny]);
      }
    }
    const covered = [...el.querySelectorAll("img,canvas,video"), ...(el.parentElement?.querySelectorAll(":scope > img") ?? [])].some((m) => m.getBoundingClientRect().width > rect.width * 0.8);
    const media = Boolean(el.closest(`${MEDIA},[style*='--picked']`)) || covered;
    const plain = !media && fill[3] > 0.99 && faint(el) > 0.99;
    boxes.push({ cls: name(el), text: label(el), ...place(rect), round, at, plain, covered, floating: el.matches(FLOATING), off, field: el.matches("input,textarea,.input") });
  }

  const marks = [];
  for (const mark of document.querySelectorAll(".recharts-surface :is(rect,path,circle)")) {
    const style = getComputedStyle(mark);
    const rect = mark.getBoundingClientRect();
    if (style.fill === "none" || rect.width < 6 || rect.height < 6 || mark.closest("defs,.recharts-tooltip-cursor") || !mark.checkVisibility()) continue;
    const fill = rgba(style.fill);
    const strength = fill[3] * Number(style.fillOpacity) * faint(mark);
    if (strength > 0.3) marks.push({ cls: name(mark), text: label(mark.closest("[class*=chart]") ?? mark), ...place(rect), colour: [...fill.slice(0, 3), strength] });
  }

  const texts = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const el = walker.currentNode.parentElement;
    if (!walker.currentNode.textContent.trim() || !el || !all.has(el) || el.closest(`${IGNORED},[aria-hidden=true],:disabled,[aria-disabled=true],[data-disabled=true]`)) continue;
    if (!el.checkVisibility({ opacityProperty: true, visibilityProperty: true })) continue;
    const range = document.createRange();
    range.selectNodeContents(walker.currentNode);
    const box = [...range.getClientRects()].find((r) => r.width > 3 && r.height > 5 && r.top >= 0 && r.bottom <= innerHeight && r.left >= 0 && r.right <= innerWidth);
    if (!box || !reaches(el, (box.left + box.right) / 2, (box.top + box.bottom) / 2)) continue;
    const style = getComputedStyle(el);
    if (style.backgroundClip === "text" || rgba(style.webkitTextFillColor)[3] === 0) continue;
    const opacity = faint(el);
    const size = Number.parseFloat(style.fontSize);
    const [r, g, b, a] = rgba(style.color);
    texts.push({ cls: name(el), text: walker.currentNode.textContent.trim().slice(0, 40), ...place(box), scroller: scrolledIn(el), colour: [r, g, b, a * opacity], media: Boolean(el.closest(MEDIA)), large: size >= 24 || (size >= 18.6 && Number(style.fontWeight) >= 700) });
  }

  const probe = document.body.appendChild(document.createElement("i"));
  const token = (variable) => {
    probe.style.color = `var(${variable})`;
    return rgba(getComputedStyle(probe).color);
  };
  const sheets = ["page", "panel", "card", "card-hover", "input", "sunken", "contrast"].map((n) => token(`--color-${n}`));
  const controls = ["--color-control", "--color-control-hover", "--default-hover"].map(token);
  const tints = [token("--color-tint"), token("--default-soft"), token("--default-soft-hover"), token("--color-glass")];
  const darkened = ["accent", "success", "warning", "danger"].map((n) => [token(`--text-color-${n}`), token(`--color-${n}`)]);
  const panel = token("--color-panel");
  sheets.push(rgba(getComputedStyle(document.body).backgroundColor), rgba(getComputedStyle(document.documentElement).backgroundColor));
  probe.remove();
  return { marks, controls, boxes, icons, shadows, repeats, empty, texts, sheets, tints, darkened, panel };
}

/** The shade most of a rectangle has, and how much of it has that shade. */
function mainShade(picture, { left, top, right, bottom }) {
  const counts = new Map();
  let total = 0;
  for (let y = Math.max(0, Math.floor(top)); y < Math.min(picture.height, bottom); y += 2) {
    for (let x = Math.max(0, Math.floor(left)); x < Math.min(picture.width, right); x += 2) {
      const rgb = picture.at(x, y);
      const key = rgb.map((v) => v >> 2).join();
      const entry = counts.get(key) ?? { n: 0, rgb };
      entry.n += 1;
      counts.set(key, entry);
      total += 1;
    }
  }
  const best = [...counts.values()].sort((a, b) => b.n - a.n)[0];
  return best ? { rgb: best.rgb, share: best.n / total } : null;
}

/** The middle of the contrasts words have with the pixels in their box; their own strokes are the lowest of them. */
function middleContrast(run, picture) {
  const ratios = [];
  for (let y = Math.max(0, Math.floor(run.top)); y < Math.min(picture.height, run.bottom); y += 2)
    for (let x = Math.max(0, Math.floor(run.left)); x < Math.min(picture.width, run.right); x += 2) {
      const back = picture.at(x, y);
      ratios.push(contrast(over(run.colour, back), back));
    }
  return ratios.sort((a, b) => a - b)[Math.floor(ratios.length * 0.6)] ?? 21;
}

/** Every broken rule on one window. `picture` is { width, height, at(x, y) => [r, g, b] } in CSS pixels. */
export function judge(found, picture, theme, { hovered = false } = {}) {
  const broken = [];
  const say = (rule, item, detail) => broken.push({ rule, cls: item.cls, text: item.text, detail, at: item.left === undefined ? null : [item.left, item.top, item.right, item.bottom] });
  const greys = [...found.sheets.filter((s) => s[3] > 0.99).map((s) => s.slice(0, 3)), [255, 255, 255]];
  const approved = [...found.controls.map((c) => c.slice(0, 3)), ...greys, ...found.tints.flatMap((t) => greys.map((g) => over(t, g))), ...found.tints.flatMap((t) => found.tints.flatMap((u) => greys.map((g) => over(u, over(t, g)))))];

  for (const box of found.boxes) {
    const steps = box.at.map(([ix, iy, ox, oy, nx, ny]) => Math.max(apart(picture.at(ix, iy), picture.at(ox, oy)), apart(picture.at(ix, iy), picture.at(nx, ny))));
    if (box.round && !box.off && !box.covered && steps.length >= 4 && steps.filter((s) => s < BOX_STEP).length >= steps.length * 0.75) say("a box is the shade of what it sits on", box, hex(picture.at(...box.at[0])));
    if (!box.plain || box.at.length < 3 || (box.right - box.left) * (box.bottom - box.top) < GREY_MIN_AREA) continue;
    // Its own shade is the one along its edge: what it holds has shades of its own.
    const edge = box.at.map(([x, y]) => picture.at(x, y));
    const rgb = edge.find((c) => edge.filter((d) => apart(c, d) <= 1).length > edge.length / 2);
    if (!rgb) continue;
    const isGrey = Math.max(...rgb) - Math.min(...rgb) <= GREY_SPREAD;
    if (isGrey && !approved.some((g) => apart(g, rgb) <= GREY_MATCH)) say("a grey outside the approved few", box, hex(rgb));
    if (box.floating && apart(rgb, found.panel.slice(0, 3)) > GREY_MATCH && isGrey) say("a menu or pop-up is not the sheet colour", box, hex(rgb));
  }
  for (const strip of found.repeats) say("a strip repeats its parent's fill", strip, strip.role);
  // Forced hover runs no script, so an icon a script reveals stays hidden.
  if (!hovered) for (const control of found.empty) say("a control with nothing visible in it", control, "");
  for (const shadow of found.shadows) say("a shadow", shadow, "");
  for (const icon of found.icons) {
    if (!hovered && !icon.isPressed && icon.opacity < FULL_STRENGTH) say("a faded icon", icon, icon.opacity.toFixed(2));
    const pair = !icon.isWorded && found.darkened.find(([word, bright]) => apart(word.slice(0, 3), bright.slice(0, 3)) > 8 && apart(word.slice(0, 3), icon.colour.slice(0, 3)) <= 1);
    if (pair) say("an icon wears the word's darker shade", icon, hex(icon.colour.slice(0, 3)));
  }
  for (const mark of found.marks) {
    const middle = picture.at((mark.left + mark.right) / 2, (mark.top + mark.bottom) / 2);
    // Scrolled under something else.
    if (mark.colour[3] > 0.99 && apart(middle, mark.colour.slice(0, 3)) > BOX_STEP) continue;
    const back = picture.at(mark.left - 3, mark.top + 2);
    if (contrast(over(mark.colour, back), back) < MARK_CONTRAST) say("a chart mark is hard to see", mark, `${hex(mark.colour.slice(0, 3))} on ${hex(back)}`);
  }
  for (const whole of found.texts) {
    const run = { ...whole, top: Math.max(whole.top, whole.scroller.top), bottom: Math.min(whole.bottom, whole.scroller.bottom) };
    const back = mainShade(picture, run);
    if (!back) continue;
    // Over a gradient or a photo no one shade is behind the words, so half the pixels round them must do.
    const ratio = back.share < 0.35 ? middleContrast(run, picture) : contrast(over(run.colour, back.rgb), back.rgb);
    // What is always dark is held to dark's bar; a control fading under the pointer is not being read.
    const bar = READABLE[hovered ? "hovered" : run.media ? "dark" : theme][run.large ? "large" : "body"];
    if (ratio < bar) say("text is hard to read", run, `${ratio.toFixed(2)} of ${bar} on ${hex(back.rgb)}`);
  }
  return broken;
}
