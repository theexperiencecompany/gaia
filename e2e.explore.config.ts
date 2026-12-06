import { github } from "@e2e-dev/github";
import type { E2EConfig } from "e2e";
import base from "./e2e.config";
import { explorerTools } from "./tests/support/explorer";

/**
 * `e2e explore` against the running dev stack, signed in as a Pro explorer
 * account that can seed its own data. Findings are the model's claims: check
 * each screenshot before filing a bug.
 *
 *   pnpm exec e2e explore --config e2e.explore.config.ts --session explorer \
 *     --agent explorer 'Explore todos like a busy professional and find bugs'
 */
export default {
  ...base,
  projectId: "gaia-explore",
  tests: ["tests/explore/*.e2e.ts"],
  agents: {
    ...base.agents,
    explorer: {
      ...base.agents.default,
      system: [
        base.agents.default.system,
        "Set up data with the seed tools instead of the UI, unless the setup flow is what you are exploring; spend your steps on the flows under test.",
      ].join(" "),
      tools: explorerTools,
    },
  },
  output: ".e2e/explore",
  reporters: ["list", github()],
} satisfies E2EConfig;
