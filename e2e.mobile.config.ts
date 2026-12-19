import { existsSync } from "node:fs";
import { loadEnvFile } from "node:process";
import { mobile } from "@e2e-dev/mobile";
import type { E2EConfig } from "e2e";

/**
 * Mobile e2e on the booted iPhone simulator against the local sim stack
 * (`mise dev --sim`; ports from `.env.worktree`). Locator tests only.
 * Build: `apps/mobile/scripts/build-ios.sh sim`; run: `pnpm exec e2e run --config e2e.mobile.config.ts`.
 */
for (const file of [".env.worktree", ".env.e2e.local"]) {
  if (existsSync(file)) loadEnvFile(file);
}

const APP_PATH =
  process.env.MOBILE_APP_PATH ??
  "./apps/mobile/ios/build/Build/Products/Release-iphonesimulator/Gaia.app";

export default {
  projectId: "gaia-mobile",
  tests: ["tests/mobile/**/*.e2e.ts"],
  targets: [
    {
      name: "iphone",
      engine: mobile({
        platform: "ios",
        device: process.env.MOBILE_SIM_DEVICE ?? "iPhone 17",
      }),
      app: {
        bundleId: "io.heygaia.gaiamobile",
        appPath: APP_PATH,
        identity: "gaia-mobile-ios",
      },
    },
  ],
  // One simulator, one dev stack: run files serially, no retries for a deterministic gate.
  workers: 1,
  retries: 0,
  timeout: 240_000,
  launchTimeout: 120_000,
  actionTimeout: 45_000,
  assertionTimeout: 25_000,
  reporters: ["list"],
  trace: "retain-on-failure",
} satisfies E2EConfig;
