import { execFileSync } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import path from "node:path";
import { describe, expect, it } from "vitest";

const WEB_ROOT = path.resolve(__dirname, "../..");
const TYPED_TYPES = path.join(WEB_ROOT, "src/lib/api/typed.types.ts");
const TYPES_LIMIT = 100_000;

/** How many types the repo's compiler creates to check one file and what it imports. */
function typesCreatedChecking(file: string): number {
  const scratch = mkdtempSync(path.join(tmpdir(), "api-types-cost-"));
  try {
    const project = path.join(scratch, "tsconfig.json");
    writeFileSync(
      project,
      JSON.stringify({
        extends: path.join(WEB_ROOT, "tsconfig.json"),
        compilerOptions: { incremental: false, types: [] },
        files: [file],
        include: [],
      }),
    );
    const tsrs = createRequire(path.join(WEB_ROOT, "../../package.json"));
    const manifest = tsrs.resolve("tsrs/package.json");
    const bin = path.join(
      path.dirname(manifest),
      (tsrs(manifest) as { bin: { tsrs: string } }).bin.tsrs,
    );
    const report = execFileSync(
      process.execPath,
      [
        bin,
        "-p",
        project,
        "--noEmit",
        "--checkers",
        "1",
        "--extendedDiagnostics",
      ],
      { encoding: "utf8" },
    );
    const types = /^Types:\s+(\d+)$/m.exec(report);
    if (!types) throw new Error(`tsrs printed no type count: ${report}`);
    return Number(types[1]);
  } finally {
    rmSync(scratch, { recursive: true });
  }
}

describe("the typed API client's types", () => {
  // Regression: one alias made 780,000 types here, 40% of the web type-check's memory.
  it("stay cheap for the compiler", () => {
    expect(typesCreatedChecking(TYPED_TYPES)).toBeLessThan(TYPES_LIMIT);
  });
});
