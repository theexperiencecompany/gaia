/**
 * Whether a screen can be read in light: what capture.mjs measures on each shot, and the
 * comparison theme-report.mjs makes with the same shot in dark.
 *
 * Contrast is measured on pixels. Each run of text is compared with a second screenshot
 * taken with all text hidden, so photos, gradients, blur and overlays count as a reader
 * sees them; an icon or picture is compared with the page without it.
 */
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const { PNG } = createRequire(join(dirname(fileURLToPath(import.meta.url)), "..", "package.json"))("pngjs");

const READABLE = 4.5;
const READABLE_LARGE = 3;
/** How far light may trail dark before a miss counts, so rounding is not a finding. */
const DARK_TOLERANCE = 0.9;
/** A picture is lost when less than this share of what dark shows is left, and less than ENOUGH_SHARE of its box. */
const VISIBLE_SHARE = 0.4;
const ENOUGH_SHARE = 0.04;
const VISIBLE_CONTRAST = 1.35;
const MAX_ICON_WIDTH = 420;
const SMEAR_MIN_PX = 40;
const SMEAR_MAX_PX = 700;

/** Runs in the page: the text a reader can see in the window, and the icons and small pictures. */
function collect(maxIconWidth) {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 1;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  const rgba = (color) => {
    ctx.clearRect(0, 0, 1, 1);
    ctx.fillStyle = color;
    ctx.fillRect(0, 0, 1, 1);
    const [r, g, b, a] = ctx.getImageData(0, 0, 1, 1).data;
    return [r, g, b, a / 255];
  };
  const seen = (el) => el.checkVisibility({ opacityProperty: true, visibilityProperty: true });
  // Under a modal, a sticky bar or a toast nobody reads it.
  const onTop = (el, box) => {
    const hit = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
    return Boolean(hit) && (el.contains(hit) || hit.contains(el));
  };
  const inWindow = (box) => box.top >= 0 && box.left >= 0 && box.bottom <= innerHeight && box.right <= innerWidth;
  const name = (el) => String(el.className?.baseVal ?? el.className).slice(0, 140);
  const place = ({ left, top, width, height }) => ({ left, top, width, height });

  const texts = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const node = walker.currentNode;
    const el = node.parentElement;
    if (!node.textContent.trim() || !el || el.closest("script,style,noscript,[aria-hidden=true],[data-sileo-viewport]") || !seen(el)) continue;
    const range = document.createRange();
    range.selectNodeContents(node);
    const box = [...range.getClientRects()].find((r) => r.width > 3 && r.height > 5 && inWindow(r));
    if (!box || !onTop(el, box)) continue;
    const style = getComputedStyle(el);
    if (style.webkitTextFillColor === "rgba(0, 0, 0, 0)" || style.backgroundClip === "text") continue;
    let opacity = 1;
    let disabled = false;
    for (let e = el; e; e = e.parentElement) {
      opacity *= Number(getComputedStyle(e).opacity);
      disabled ||= e.matches(":disabled,[aria-disabled=true],[data-disabled=true]");
    }
    if (disabled) continue;
    const color = rgba(style.color);
    const size = Number.parseFloat(style.fontSize);
    texts.push({
      text: node.textContent.trim().slice(0, 40),
      cls: name(el),
      ...place(box),
      color: [...color.slice(0, 3), color[3] * opacity],
      large: size >= 24 || (size >= 18.6 && Number(style.fontWeight) >= 700),
    });
  }

  const icons = [];
  for (const el of document.querySelectorAll("img,svg")) {
    if (el.parentElement?.closest("svg") || el.closest("[data-one-tone],[data-sileo-viewport]") || !seen(el)) continue;
    const box = el.getBoundingClientRect();
    if (box.width < 8 || box.height < 8 || box.width > maxIconWidth || !inWindow(box) || !onTop(el, box)) continue;
    const label = el.getAttribute("alt") || el.closest("[aria-label]")?.getAttribute("aria-label") || el.closest("a,button,li")?.textContent?.trim().slice(0, 30) || "";
    icons.push({ text: `<${el.tagName.toLowerCase()}> ${label}`, cls: name(el), ...place(box) });
  }
  return { texts, icons };
}

const channel = (v) => (v / 255 <= 0.03928 ? v / 255 / 12.92 : ((v / 255 + 0.055) / 1.055) ** 2.4);
const luminance = ([r, g, b]) => 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
function contrast(a, b) {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}
const pixel = (png, x, y) => {
  const i = (y * png.width + x) * 4;
  return [png.data[i], png.data[i + 1], png.data[i + 2]];
};

/** The contrast most of the text's box has: the 20th percentile over the pixels painted behind it. */
function textContrast(run, bare) {
  const ratios = [];
  const step = Math.max(1, Math.floor(run.width / 24));
  for (let y = Math.floor(run.top); y < Math.min(bare.height, run.top + run.height); y += 3) {
    for (let x = Math.floor(run.left); x < Math.min(bare.width, run.left + run.width); x += step) {
      const back = pixel(bare, x, y);
      const ink = back.map((v, k) => run.color[k] * run.color[3] + v * (1 - run.color[3]));
      ratios.push(contrast(ink, back));
    }
  }
  ratios.sort((a, b) => a - b);
  return Number((ratios[Math.floor(ratios.length * 0.2)] ?? 21).toFixed(2));
}

/** The share of an icon's box that stands out from the page without the icon. */
function visibleShare(box, shown, without) {
  let visible = 0;
  let total = 0;
  for (let y = Math.floor(box.top); y < Math.min(shown.height, box.top + box.height); y += 2) {
    for (let x = Math.floor(box.left); x < Math.min(shown.width, box.left + box.width); x += 2) {
      total += 1;
      if (contrast(pixel(shown, x, y), pixel(without, x, y)) >= VISIBLE_CONTRAST) visible += 1;
    }
  }
  return total ? Number((visible / total).toFixed(3)) : 0;
}

/** Heights where most of the width slides from near-black to near-white: a dark picture smeared into a light page. */
export function smears(png) {
  const step = 4;
  const columns = Array.from({ length: 15 }, (_, i) => Math.floor(((i + 0.5) * png.width) / 15));
  const bands = new Map();
  for (const x of columns) {
    const light = [];
    for (let y = 0; y < png.height; y += step) light.push(luminance(pixel(png, x, y)));
    for (const dir of [1, -1]) {
      for (let start = 0; start < light.length; start += 1) {
        if (light[start] > 0.08 || (light[start - dir] ?? 1) < light[start]) continue;
        let at = start;
        while (light[at + dir] > light[at] && light[at + dir] - light[at] < 0.2) at += dir;
        const length = Math.abs(at - start) * step;
        if (light[at] >= 0.85 && length >= SMEAR_MIN_PX && length <= SMEAR_MAX_PX) {
          const band = Math.round((at * step) / 120) * 120;
          bands.set(band, (bands.get(band) ?? new Set()).add(x));
        }
      }
    }
  }
  return [...bands].filter(([, xs]) => xs.size >= columns.length * 0.6).map(([y]) => y);
}

const HIDE_TEXT = "*,*::before,*::after,::placeholder{color:transparent!important;-webkit-text-fill-color:transparent!important;text-shadow:none!important}";
const HIDE_ICONS = "[data-review-icon]{visibility:hidden!important}";

/** Measure the window as it stands. The page is left as it was found. */
export async function measureWindow(page) {
  const { texts, icons } = await page.evaluate(collect, MAX_ICON_WIDTH);
  const shoot = async () => PNG.sync.read(await page.screenshot({ animations: "disabled", caret: "hide", scale: "css" }));
  const shown = await shoot();
  const noText = await page.addStyleTag({ content: HIDE_TEXT });
  const bare = await shoot();
  await noText.evaluate((el) => el.remove());
  await page.evaluate((max) => {
    for (const e of document.querySelectorAll("img,svg")) if (e.getBoundingClientRect().width <= max) e.setAttribute("data-review-icon", "");
  }, MAX_ICON_WIDTH);
  const noIcons = await page.addStyleTag({ content: HIDE_ICONS });
  const without = await shoot();
  await noIcons.evaluate((el) => el.remove());
  const key = ({ text, cls }) => ({ text, cls });
  return {
    texts: texts.map((run) => ({ ...key(run), large: run.large, ratio: textContrast(run, bare) })),
    icons: icons.map((icon) => ({ ...key(icon), share: visibleShare(icon, shown, without) })),
    smears: smears(shown),
  };
}

export const mergeMeasures = (list) => ({
  texts: list.flatMap((m) => m.texts),
  icons: list.flatMap((m) => m.icons),
  smears: list.flatMap((m, i) => m.smears.map((y) => `window ${i + 1}, ${y}px`)),
});

export const idOf = ({ text, cls }) => `${text}|${cls}`;
/** The worst a piece of text or an icon does on the dark side, which is all light has to match. */
function worst(items, field) {
  const out = new Map();
  for (const item of items) out.set(idOf(item), Math.min(out.get(idOf(item)) ?? Number.POSITIVE_INFINITY, item[field]));
  return out;
}

/** What a reader loses by switching this screen to light; empty when nothing. */
export function lostInLight(dark, light) {
  const darkText = worst(dark.texts, "ratio");
  const darkIcons = worst(dark.icons, "share");
  const findings = new Map();
  for (const run of light.texts) {
    const bar = run.large ? READABLE_LARGE : READABLE;
    if (run.ratio < bar && run.ratio < Math.min(darkText.get(idOf(run)) ?? bar, bar) * DARK_TOLERANCE)
      findings.set(idOf(run), { kind: "text", text: run.text, cls: run.cls, light: run.ratio, dark: darkText.get(idOf(run)) ?? null });
  }
  for (const icon of light.icons) {
    const before = darkIcons.get(idOf(icon)) ?? 0;
    if (before > 0.05 && icon.share < Math.min(before * VISIBLE_SHARE, ENOUGH_SHARE))
      findings.set(idOf(icon), { kind: "picture", text: icon.text, cls: icon.cls, light: icon.share, dark: before });
  }
  for (const at of light.smears) findings.set(at, { kind: "smear", text: `dark smears into white at ${at}`, cls: "", light: 0, dark: null });
  return [...findings.values()];
}
