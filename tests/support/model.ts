/**
 * An OpenAI-compatible model pointed at OpenCode Go, with the client
 * `User-Agent` and `x-opencode-session` header Go asks for.
 */
import { randomUUID } from "node:crypto";
import { createOpenAICompatible } from "@ai-sdk/openai-compatible";
import { budgetedFetch, spendExtractor } from "./model-budget";

const BASE_URL =
  process.env.OPENCODE_GO_BASE_URL ||
  "https://opencode.ai/inference/go/openai/v1";

const DEFAULT_MODEL = process.env.OPENCODE_MODEL || "deepseek-v4.1-flash";

/** One per worker, so the provider can route and prompt-cache a whole run. */
const SESSION = `gaia-e2e_${randomUUID()}`;

/**
 * Off unless E2E_LIVE_MODEL=1: agent steps replay committed recordings and never
 * reach a model, in CI and locally. Read at call time, after e2e.config.ts loads
 * .env.e2e.local.
 */
export function liveModel(): boolean {
  return process.env.E2E_LIVE_MODEL === "1";
}

const RECORD =
  "this agent step has no replayable recording, and e2e never calls the model by default. " +
  "Record this one test against a running `mise dev --sim` with `mise e2e:record <file>:<line>`, " +
  "and commit the changed .e2e/cache files.";

function replayOnlyModel(modelId: string) {
  return createOpenAICompatible({
    name: "replay-only",
    baseURL: "http://replay-only.invalid",
    fetch: () => Promise.reject(new Error(RECORD)),
  }).chatModel(modelId);
}

export function agentModel(modelId: string = DEFAULT_MODEL) {
  if (!liveModel()) return replayOnlyModel(modelId);

  const apiKey = process.env.OPENCODE_API_KEY;
  if (apiKey === undefined || apiKey === "") {
    throw new Error("E2E_LIVE_MODEL=1 needs OPENCODE_API_KEY");
  }

  const provider = createOpenAICompatible({
    name: "opencode-go",
    baseURL: BASE_URL,
    apiKey,
    includeUsage: true,
    // Without it a screenshot is sent as base64 text: 60k tokens the model cannot see, resent every turn.
    supportsMultiPartToolContent: true,
    fetch: budgetedFetch,
    metadataExtractor: spendExtractor,
    headers: {
      "User-Agent": "gaia-e2e/1.0",
      "x-opencode-session": SESSION,
    },
  });

  return provider.chatModel(modelId);
}
