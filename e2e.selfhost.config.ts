import { htmlReporter } from "@e2e-dev/html-reporter";
import { web } from "@e2e-dev/web";
import type { E2EConfig } from "e2e";

/**
 * The self-host end-to-end journey, run by the selfhost-e2e lane against a
 * stack `gaia up` booted on the runner (see scripts/ci/selfhost.sh). One
 * stateful journey, so one worker in file order, and every test keeps its
 * trace: the lane uploads them.
 *
 *   SELFHOST_URL=http://localhost:3000 pnpm exec e2e run \
 *     --config e2e.selfhost.config.ts
 */
export default {
  projectId: "gaia-selfhost",
  tests: ["tests/selfhost/**/*.e2e.ts"],
  targets: [
    {
      name: "chromium",
      engine: web({ browser: "chromium" }),
      app: { url: process.env.SELFHOST_URL ?? "http://localhost:3000" },
    },
  ],
  timeout: 300_000,
  actionTimeout: 30_000,
  assertionTimeout: 60_000,
  retries: 0,
  fullyParallel: false,
  workers: 1,
  output: ".e2e/selfhost",
  reporters: ["list", htmlReporter()],
  trace: "retain-on-failure",
} satisfies E2EConfig;
