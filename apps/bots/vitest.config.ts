import path from "node:path";
import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    // Per project: parallel nx test tasks sharing the root cache race to clear it (ENOTEMPTY).
    fsModuleCachePath: "node_modules/.vitest-cache",
    // Root __tests__ plus every co-located test — narrow globs silently drop
    // any test placed next to its module.
    include: ["__tests__/**/*.test.ts", "src/**/*.test.ts"],
    globals: true,
    testTimeout: 15000,
    hookTimeout: 10000,
    fileParallelism: false,
    sequence: {
      concurrent: false,
    },
    reporters: ["verbose"],
    logHeapUsage: false,
    silent: false,
  },
  resolve: {
    alias: {
      // Longest prefix first: Vitest matches these in order, so a bare
      // "@gaia/shared" entry above would swallow the subpath and resolve it to
      // "src/index.ts/analytics".
      "@gaia/shared/analytics": path.resolve(
        __dirname,
        "../../libs/shared/ts/src/analytics/index.ts",
      ),
      "@gaia/shared/bots": path.resolve(
        __dirname,
        "../../libs/shared/ts/src/bots/index.ts",
      ),
      "@gaia/shared/chat/fixtures": path.resolve(
        __dirname,
        "../../libs/shared/ts/src/chat/fixtures.ts",
      ),
      "@gaia/shared": path.resolve(
        __dirname,
        "../../libs/shared/ts/src/index.ts",
      ),
    },
  },
});
