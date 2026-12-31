#!/usr/bin/env node
/**
 * Parse scripts/ci/lib/web_perf_budgets.py directly in Node without spawning a
 * subprocess, keeping web_perf_budgets.py as the single ratcheted source of
 * truth for both Python (baseline-growth) and Node (verify-page-bundles,
 * perf-invariants).
 */
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const BUDGETS_PATH = join(
  dirname(fileURLToPath(import.meta.url)),
  "lib",
  "web_perf_budgets.py",
);

function extractBlock(source, varName, openChar, closeChar) {
  const decl = new RegExp(`^${varName}\\b[^=]*=\\s*\\${openChar}`, "m");
  const match = decl.exec(source);
  if (!match) {
    throw new Error(`load-web-perf-budgets: missing ${varName} in ${BUDGETS_PATH}`);
  }
  let depth = 0;
  let inString = null;
  let escaped = false;
  const start = match.index + match[0].length - 1;
  for (let i = start; i < source.length; i += 1) {
    const ch = source[i];
    if (inString) {
      if (escaped) {
        escaped = false;
      } else if (ch === "\\") {
        escaped = true;
      } else if (ch === inString) {
        inString = null;
      }
      continue;
    }
    if (ch === "#") {
      while (i < source.length && source[i] !== "\n") i += 1;
      continue;
    }
    if (ch === '"' || ch === "'") {
      inString = ch;
      continue;
    }
    if (ch === openChar) depth += 1;
    else if (ch === closeChar) {
      depth -= 1;
      if (depth === 0) return source.slice(start + 1, i);
    }
  }
  throw new Error(`load-web-perf-budgets: unterminated ${varName} in ${BUDGETS_PATH}`);
}

function parseNumericDict(source, varName) {
  const body = extractBlock(source, varName, "{", "}");
  const out = {};
  const entryRe = /"([^"]+)"\s*:\s*(\d+(?:\.\d+)?)/g;
  for (const match of body.matchAll(entryRe)) {
    out[match[1]] = Number(match[2]);
  }
  return out;
}

function parsePairTuple(source, varName, valueKey) {
  const body = extractBlock(source, varName, "(", ")");
  const out = [];
  const pairRe = /\(\s*"([^"]+)"\s*,\s*r?"((?:[^"\\]|\\.)*)"\s*,?\s*\)/g;
  for (const match of body.matchAll(pairRe)) {
    out.push({ label: match[1], [valueKey]: match[2] });
  }
  return out;
}

export function loadWebPerfBudgets() {
  const source = readFileSync(BUDGETS_PATH, "utf8");
  return {
    jsBudgetsKB: parseNumericDict(source, "WEB_JS_BUDGETS_KB"),
    cssBudgetsKB: parseNumericDict(source, "WEB_CSS_BUDGETS_KB"),
    runtimeBudgets: parseNumericDict(source, "WEB_RUNTIME_BUDGETS"),
    devBudgets: parseNumericDict(source, "WEB_DEV_BUDGETS"),
    forbiddenLandingSources: parsePairTuple(
      source,
      "WEB_FORBIDDEN_LANDING_SOURCES",
      "pattern",
    ),
    forbiddenAppSources: parsePairTuple(
      source,
      "WEB_FORBIDDEN_APP_SOURCES",
      "pattern",
    ),
    forbiddenChatSources: parsePairTuple(
      source,
      "WEB_FORBIDDEN_CHAT_SOURCES",
      "pattern",
    ),
    forbiddenLandingCss: parsePairTuple(
      source,
      "WEB_FORBIDDEN_LANDING_CSS",
      "needle",
    ),
  };
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  console.log(JSON.stringify(loadWebPerfBudgets()));
}
