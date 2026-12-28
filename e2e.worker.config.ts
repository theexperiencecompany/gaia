import { web } from "@e2e-dev/web";
import type { E2EConfig } from "e2e";

/**
 * The built Cloudflare worker that `scripts/ci/smoke-worker.sh` boots in
 * workerd. It needs no API or seeded user.
 *
 *   bash scripts/ci/smoke-worker.sh          # boots workerd on :8787
 *   SMOKE_BASE_URL=http://127.0.0.1:8787 pnpm exec e2e run \
 *     --config e2e.worker.config.ts
 */
const baseURL = process.env.SMOKE_BASE_URL;
if (!baseURL) {
  throw new Error(
    "SMOKE_BASE_URL is unset: boot the worker with scripts/ci/smoke-worker.sh and run e2e with SMOKE_BASE_URL set to its URL",
  );
}

export default {
  projectId: "gaia-worker",
  tests: ["tests/worker/**/*.e2e.ts"],
  targets: [
    {
      name: "chrome",
      engine: web({
        browser: "chromium",
        viewport: { width: 1280, height: 720 },
      }),
      app: { url: baseURL },
    },
    {
      // Safari's engine: smoke-worker.sh gives it only what the two are known to do differently.
      name: "safari",
      engine: web({
        browser: "webkit",
        viewport: { width: 1280, height: 720 },
      }),
      app: { url: baseURL },
    },
  ],
  timeout: 45_000,
  actionTimeout: 20_000,
  assertionTimeout: 15_000,
  // Match the Playwright config: a deterministic gate does not retry.
  retries: 0,
  // Stateless read-only routes against one single-threaded workerd instance; 3 workers
  // keeps 1 core free for workerd while spreading styled-routes' 23 pages across cores.
  fullyParallel: true,
  workers: 3,
  output: ".e2e/worker",
  reporters: ["list"],
  trace: "off",
} satisfies E2EConfig;
