import { existsSync } from "node:fs";
import { loadEnvFile } from "node:process";
import { mobile } from "@e2e-dev/mobile";
import type { E2EConfig } from "e2e";

/**
 * Mobile e2e: drives the rebuilt iOS app on the booted iPhone simulator
 * against the already-running local GAIA sim stack (mise dev --sim, ports from
 * .env.worktree). Deterministic locator tests only — no model is called.
 *
 * Build the simulator app first:
 *   cd apps/mobile/ios && xcodebuild -workspace Gaia.xcworkspace -scheme Gaia \
 *     -configuration Release -sdk iphonesimulator -derivedDataPath build \
 *     CODE_SIGNING_ALLOWED=NO build
 * Then run:
 *   pnpm exec e2e run --config e2e.mobile.config.ts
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
  launchTimeout: 90_000,
  actionTimeout: 15_000,
  assertionTimeout: 20_000,
  reporters: ["list"],
  trace: "retain-on-failure",
} satisfies E2EConfig;
