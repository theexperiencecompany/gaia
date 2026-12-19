#!/usr/bin/env node
/**
 * Remove the desktop-only wake-word ONNX assets (~17MiB: WASM + ONNX models) from the Worker script bundle.
 * OpenNext copies public/ into .open-next/server-functions/<fn>/apps/web/public/, where the 12.7MiB CPU wasm trips the 10MiB total-script limit.
 * .open-next/assets/ keeps them: the desktop app loads heygaia.io/wake-listener, which fetches them as static assets (25MiB per-file limit).
 * Run after `opennextjs-cloudflare build`, alongside promote-static.
 */
import { existsSync, readdirSync, rmSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const SERVER_FUNCTIONS_DIR = join(root, ".open-next", "server-functions");

// Asset directory names that exist only for the Electron desktop shell.
const DESKTOP_ONLY_DIRS = new Set(["wake-word"]);

if (!existsSync(SERVER_FUNCTIONS_DIR)) {
  console.error(
    `[prune-desktop-assets] ${SERVER_FUNCTIONS_DIR} missing — run the build first.`,
  );
  process.exit(1);
}

/**
 * Recursively collect every desktop-only directory under `dir`. Does not
 * descend into a match (nothing useful lives below it).
 */
function collect(dir, found) {
  let entries;
  try {
    entries = readdirSync(dir, { withFileTypes: true });
  } catch (error) {
    // A directory may vanish between discovery and read; that's expected.
    // Any other failure (permissions, I/O) must fail the build loudly rather
    // than silently skip pruning and ship a too-large Worker.
    if (error?.code === "ENOENT") return found;
    throw error;
  }
  for (const entry of entries) {
    if (!entry.isDirectory()) continue;
    const full = join(dir, entry.name);
    if (DESKTOP_ONLY_DIRS.has(entry.name)) {
      found.push(full);
    } else {
      collect(full, found);
    }
  }
  return found;
}

const targets = collect(SERVER_FUNCTIONS_DIR, []);
for (const target of targets) {
  rmSync(target, { recursive: true, force: true });
}

console.log(
  targets.length
    ? `[prune-desktop-assets] removed ${targets.length} desktop-only tree(s) from the Worker bundle:\n${targets
        .map((t) => `  - ${relative(root, t)}`)
        .join("\n")}`
    : "[prune-desktop-assets] no desktop-only assets present — nothing to prune.",
);
