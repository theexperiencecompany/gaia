import { existsSync } from "node:fs";
import { loadEnvFile } from "node:process";
import { github } from "@e2e-dev/github";
import { htmlReporter } from "@e2e-dev/html-reporter";
import { web } from "@e2e-dev/web";
import type { E2EConfig } from "e2e";
import { liveStepWarnings } from "./tests/support/live-steps";
import { agentModel, liveModel } from "./tests/support/model";

/**
 * e2e config: runs against an already-running dev stack on this worktree's
 * ports (`.env.worktree`), with the dev auth bypass and no saved session.
 */
for (const file of [".env.worktree", ".env.e2e.local"]) {
  if (existsSync(file)) loadEnvFile(file);
}

const WEB_PORT = process.env.WEB_PORT ?? "3000";

export default {
  projectId: "gaia-web",
  // The dev-stack suite only. `tests/<suite>/` holds the specialized suites,
  // each with its own e2e.<suite>.config.ts and stack.
  tests: ["tests/*.e2e.ts", "tests/flows/**/*.e2e.ts"],
  targets: [
    {
      name: "web",
      // Matches web-screens (browser.mjs): keeps the WebGL2 Rive mascot in its
      // calm still frame so GPU-less CI runners don't spend ~100s/shard in CPU SwiftShader.
      // The live animated mascot is still exercised by e2e.worker.config.ts.
      engine: web({ reducedMotion: "reduce" }),
      app: {
        url: process.env.APP_URL ?? `http://localhost:${WEB_PORT}`,
        // Keeps replay-cache keys stable when a preview URL changes.
        identity: "gaia-web",
      },
    },
  ],
  agents: {
    default: {
      model: agentModel(),
      system: [
        "This is GAIA, an AI assistant web app, running against its development stack.",
        "Each test signs in through the dev auth bypass as its own fresh account; there is no login screen and onboarding is already complete.",
        "Main routes: /c is chat (composer placeholder 'What can I do for you today?'), /todos, /calendar, /workflows, /integrations, /settings.",
        "Name controls as the UI labels them, and confirm each mutation on screen before you finish the goal.",
      ].join(" "),
      // The longest goal (onboarding) takes 9 model calls; a step past this is lost, not slow.
      maxSteps: 15,
      maxModelCalls: 15,
    },
  },
  // Unless E2E_LIVE_MODEL=1, a stale recording fails with REPLAY_STALE instead
  // of handing the step to the model.
  cache: { strict: !liveModel() },
  timeout: 180_000,
  // Next dev compiles routes on first visit; a cold page can spend several
  // seconds before the shell renders, so give locators more than the 5s default.
  assertionTimeout: 30_000,
  // Every test mints its own fresh dev account (fixtures.ts) and scripted LLM turns
  // are stateless per request, so tests inside one file run in parallel too.
  fullyParallel: true,
  workers: 3,
  // Match the Playwright config: a deterministic gate does not retry.
  retries: 0,
  // github() posts one PR comment per run from Actions and is silent elsewhere.
  reporters: ["list", "junit", htmlReporter(), github(), liveStepWarnings()],
  trace: "retain-on-failure",
} satisfies E2EConfig;
