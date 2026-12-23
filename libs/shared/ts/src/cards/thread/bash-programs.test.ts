import { describe, expect, it } from "vitest";
import { BASH_PROGRAM_ICONS, bashProgramIcon } from "./bash-programs";

const PROGRAMS_WITH_A_TILE = [
  "node",
  "npm",
  "pnpm",
  "yarn",
  "bun",
  "deno",
  "npx",
  "python",
  "pip",
  "uv",
  "pytest",
  "ruby",
  "go",
  "cargo",
  "java",
  "mvn",
  "gradle",
  "php",
  "composer",
  "dotnet",
  "git",
  "gh",
  "docker",
  "kubectl",
  "helm",
  "terraform",
  "aws",
  "gcloud",
  "az",
  "curl",
  "wget",
  "jq",
  "make",
  "ffmpeg",
  "psql",
  "mysql",
  "redis-cli",
  "mongosh",
  "sqlite3",
  "brew",
  "apt",
  "vercel",
  "wrangler",
  "flyctl",
  "supabase",
  "stripe",
  "heroku",
  "railway",
];

describe("bashProgramIcon", () => {
  it.each(PROGRAMS_WITH_A_TILE)("has a tile for %s", (program) => {
    expect(BASH_PROGRAM_ICONS[program]).toBeDefined();
  });

  it("tints every tile with its own brand colour, not a shared tone", () => {
    const brands = Object.values(BASH_PROGRAM_ICONS).map((icon) => icon.brand);
    expect(brands.every((brand) => /^#[0-9A-F]{6}$/i.test(brand))).toBe(true);
    expect(BASH_PROGRAM_ICONS.npm.brand).not.toBe(
      BASH_PROGRAM_ICONS.node.brand,
    );
    expect(BASH_PROGRAM_ICONS.git.brand).not.toBe(
      BASH_PROGRAM_ICONS.docker.brand,
    );
  });

  it("uses the launched tool's tile when it has one", () => {
    expect(bashProgramIcon("pytest", "uv")).toBe(BASH_PROGRAM_ICONS.pytest);
  });

  it("falls back to the launcher's tile when the launched tool has none", () => {
    expect(bashProgramIcon("vitest", "npx")).toBe(BASH_PROGRAM_ICONS.npx);
  });

  it("has no tile for an unknown program, so the terminal icon shows", () => {
    expect(bashProgramIcon("frobnicate", "frobnicate")).toBeNull();
  });
});
