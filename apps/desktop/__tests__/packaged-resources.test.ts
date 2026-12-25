/**
 * Files the main process opens at runtime must be shipped by electron-builder.
 *
 * In dev they are read from resources/, so a file missing from extraResources
 * only shows in an installed copy: the tray icon was blank there.
 */

import { existsSync, readdirSync, readFileSync } from "node:fs";
import { join, posix } from "node:path";
import { describe, expect, it } from "vitest";

const ROOT = join(import.meta.dirname, "..");
const RESOURCE = /"((?:icons|app-icons)\/[\w@.-]+\.png|offline\.html)"/g;

const opened = [
  ...new Set(
    readdirSync(join(ROOT, "src/main"), { recursive: true, encoding: "utf8" })
      .filter((file) => file.endsWith(".ts"))
      .flatMap((file) => [
        ...readFileSync(join(ROOT, "src/main", file), "utf8").matchAll(
          RESOURCE,
        ),
      ])
      .map((match) => match[1]),
  ),
];

/** Every packaged path the extraResources block of electron-builder.yml makes. */
function shippedFiles(): string[] {
  const file = readFileSync(join(ROOT, "electron-builder.yml"), "utf8");
  // A Windows checkout may have turned the line endings.
  const config = file.replaceAll("\r\n", "\n");
  const block = /^extraResources:\n((?: .*\n|\n)*)/m.exec(config)?.[1] ?? "";
  return block
    .split(/^ {2}- from: /m)
    .slice(1)
    .flatMap((entry) => {
      const from = join(ROOT, entry.split("\n")[0]);
      const to = /^ {4}to: (.*)$/m.exec(entry)?.[1] ?? "";
      if (/\.\w+$/.test(from)) return existsSync(from) ? [to] : [];
      const wanted = [...entry.matchAll(/^ {6}- (.*)$/gm)].map((m) => m[1]);
      return readdirSync(from)
        .filter(
          (file) =>
            wanted.length === 0 ||
            wanted.some((glob) => posix.matchesGlob(file, glob)),
        )
        .map((file) => posix.join(to, file));
    });
}

describe("packaged resources", () => {
  it("finds the files the main process opens", () => {
    expect(opened).toContain("icons/24x24.png");
  });

  it.each(opened)("ships %s", (file) => {
    expect(shippedFiles()).toContain(file);
  });
});
