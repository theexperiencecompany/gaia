import { createEmailClient } from "@opencoredev/email-sdk";
import { cloudflare } from "@opencoredev/email-sdk/cloudflare";
import type { Env } from "./env";

/** The provider adapters email goes out through; the Workflow owns retries, so the SDK tries once. */
export function createMailer(env: Pick<Env, "EMAIL">) {
  return createEmailClient({
    adapters: [cloudflare({ binding: env.EMAIL })],
    retry: { maxAttempts: 1 },
    telemetry: false,
  });
}
