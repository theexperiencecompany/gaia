/**
 * Compile the shipped stylesheets and resolve every declaration for one theme.
 *
 * A theme change is safe for dark when each rule still computes to the same dark value,
 * whatever variables it now goes through. Shared by the dark lock and the theme tests.
 */
import fs from "node:fs";
import path from "node:path";
import tailwind from "@tailwindcss/postcss";
import postcss from "postcss";
import { AREAS, BASE } from "./generate-area-css.mjs";

const STYLES = path.resolve(import.meta.dirname, "../src/app/styles");
export const SHEETS = [BASE, ...AREAS];

export async function compileSheet(sheet) {
  const from = path.join(STYLES, `${sheet}.css`);
  const result = await postcss([tailwind({ optimize: false })]).process(fs.readFileSync(from, "utf8"), { from });
  return result.root;
}

function atRuleChain(node) {
  const chain = [];
  for (let at = node.parent; at && at.type !== "root"; at = at.parent) {
    chain.unshift(at.type === "atrule" ? `@${at.name} ${at.params}`.trim() : at.selector);
  }
  return chain;
}

/** Selectors that set a token on the page root for this theme. */
function setsRootToken(selector, theme) {
  return selector.split(",").some((s) => [":root", ":host", "html", `.${theme}`, `:root.${theme}`, `html.${theme}`].includes(s.trim()));
}

function layerOf(chain) {
  return chain.find((part) => part.startsWith("@layer "))?.slice(7) ?? null;
}

/** The custom properties the page root ends up with, by layer order, then source order. */
export function rootTokens(roots, theme) {
  const layers = [];
  const found = new Map();
  let order = 0;
  for (const root of roots) {
    root.walkAtRules("layer", (rule) => {
      for (const name of rule.params.split(",").map((s) => s.trim())) if (name && !layers.includes(name)) layers.push(name);
    });
    root.walkDecls(/^--/, (decl) => {
      if (decl.parent.type !== "rule" || !setsRootToken(decl.parent.selector, theme)) return;
      const chain = atRuleChain(decl.parent);
      if (chain.some((part) => /^@(media|container)/.test(part))) return;
      const layer = layerOf(chain);
      const rank = layer === null ? Number.MAX_SAFE_INTEGER : layers.indexOf(layer);
      order += 1;
      const held = found.get(decl.prop);
      if (!held || rank > held.rank || (rank === held.rank && order > held.order)) {
        found.set(decl.prop, { value: decl.value, rank, order });
      }
    });
  }
  return new Map([...found].map(([token, { value }]) => [token, value]));
}

const VAR = /var\(\s*(--[\w-]+)\s*(?:,((?:[^()]|\([^()]*\))*))?\)/;

/** Substitute every root token, so two spellings of one colour compare equal; a token set nowhere stays as written. */
export function resolveValue(value, tokens, depth = 0) {
  const match = depth < 200 ? value.match(VAR) : null;
  if (!match) return value.replace(/\s+/g, " ").trim();
  const [whole, token, fallback] = match;
  const before = value.slice(0, match.index);
  const after = value.slice(match.index + whole.length);
  const replacement = tokens.get(token) ?? fallback?.trim();
  if (replacement !== undefined) return resolveValue(before + replacement + after, tokens, depth + 1);
  return `${before}${whole}${resolveValue(after, tokens, depth + 1)}`.replace(/\s+/g, " ").trim();
}

/** Every declaration of a sheet as "context | selector | property: resolved value", in cascade order. */
export function resolvedDeclarations(root, tokens) {
  const lines = [];
  root.walkDecls((decl) => {
    if (decl.parent.type !== "rule") return;
    const own = decl.prop.startsWith("--") && setsRootToken(decl.parent.selector, "dark");
    if (own || setsRootToken(decl.parent.selector, "light")&&decl.prop.startsWith("--")) return;
    lines.push(
      `${atRuleChain(decl.parent).join(" ")} | ${decl.parent.selector.replace(/\s+/g, " ")} | ${decl.prop}: ${resolveValue(decl.value, tokens)}${decl.important ? " !important" : ""}`,
    );
  });
  return lines;
}
