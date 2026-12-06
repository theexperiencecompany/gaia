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

export function agentModel(modelId: string = DEFAULT_MODEL) {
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
