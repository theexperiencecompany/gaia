/**
 * An OpenAI-compatible model pointed at OpenCode Go, with the client
 * `User-Agent` and `x-opencode-session` header Go asks for.
 */
import { randomUUID } from "node:crypto";
import { createOpenAICompatible } from "@ai-sdk/openai-compatible";
import { opencodeConsole } from "e2e/oauth/opencode-console";

const BASE_URL =
  process.env.OPENCODE_GO_BASE_URL ||
  "https://opencode.ai/inference/go/openai/v1";

const DEFAULT_MODEL = process.env.OPENCODE_MODEL || "deepseek-v4.1-flash";

/** One per worker, so the provider can route and prompt-cache a whole run. */
const SESSION = `gaia-e2e_${randomUUID()}`;

/**
 * CI's mode: agent steps replay committed recordings and never reach a model.
 * Read at call time, after e2e.config.ts loads .env.e2e.local, so the file can set it too.
 * A stale recording fails as REPLAY_STALE (strict cache); a step with no
 * recording reaches the model below, which refuses with the fix.
 */
export function replayOnly(): boolean {
  return process.env.E2E_REPLAY_ONLY === "1";
}

const RE_RECORD =
  "E2E_REPLAY_ONLY: this agent step has no replayable recording, and CI never calls the model. " +
  "Re-record it locally: boot the sim stack (mise dev --sim), run `pnpm exec e2e run <file>:<line>` " +
  "with E2E_REPLAY_ONLY unset, and commit the changed .e2e/cache files.";

function replayOnlyModel(modelId: string) {
  return createOpenAICompatible({
    name: "replay-only",
    baseURL: "http://replay-only.invalid",
    fetch: () => Promise.reject(new Error(RE_RECORD)),
  }).chatModel(modelId);
}

export function agentModel(modelId: string = DEFAULT_MODEL) {
  if (replayOnly()) return replayOnlyModel(modelId);

  const apiKey = process.env.OPENCODE_API_KEY;

  if (apiKey === undefined || apiKey === "") {
    return opencodeConsole(
      modelId.startsWith("go/") ? modelId : `go/${modelId}`,
    );
  }

  const provider = createOpenAICompatible({
    name: "opencode-go",
    baseURL: BASE_URL,
    apiKey,
    includeUsage: true,
    headers: {
      "User-Agent": "gaia-e2e/1.0",
      "x-opencode-session": SESSION,
    },
  });

  return provider.chatModel(modelId);
}
