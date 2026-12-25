// @vitest-environment jsdom
import { AbacusIcon } from "@icons";
import { describe, expect, it } from "vitest";
import config from "../../vitest.config";

// Vitest's own record of what this file's worker has loaded.
declare const __vitest_worker__: {
  evaluatedModules: { idToModuleMap: Map<string, unknown> };
};

describe("memory one vitest run takes", () => {
  it("loads the icon barrel as one pre-bundled file", () => {
    expect(AbacusIcon).toBeDefined();
    const icons = [
      ...__vitest_worker__.evaluatedModules.idToModuleMap.keys(),
    ].filter((id) => id.includes("gaia-icons"));
    expect(icons).toEqual([expect.stringContaining("/deps/")]);
  });

  it("caps the workers and the heap each one may fill", () => {
    expect(config.test?.maxWorkers).toBeLessThanOrEqual(4);
    expect(process.execArgv).toContain("--max-old-space-size=512");
  });
});
