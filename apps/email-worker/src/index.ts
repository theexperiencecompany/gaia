/**
 * GAIA's outbound email. The API posts one message; it is stored as a Workflow
 * instance before the 202, so an accepted email survives a crash of either side.
 */
import { createHash, timingSafeEqual } from "node:crypto";
import type { Env } from "./env";
import { type OutboundEmail, OutboundEmailSchema } from "./message";

export { EmailDelivery } from "./delivery";

const EMAILS_PATH = "/emails";
const IDEMPOTENCY_HEADER = "Idempotency-Key";
// How long a key still stops a repeat. The API's retries and sweeps end within a day.
const RETENTION = {
  successRetention: "3 days",
  errorRetention: "14 days",
} as const;

const sha256 = (value: string) => createHash("sha256").update(value).digest();

function authorized(request: Request, env: Env): boolean {
  // An unset secret reads as undefined, and "Bearer undefined" is guessable.
  if (!env.EMAIL_WORKER_TOKEN) return false;
  const given = request.headers.get("Authorization") ?? "";
  return timingSafeEqual(
    sha256(given),
    sha256(`Bearer ${env.EMAIL_WORKER_TOKEN}`),
  );
}

/** Store the email as a delivery, unless this id already has one. */
async function startDelivery(
  env: Env,
  id: string,
  params: OutboundEmail,
): Promise<void> {
  try {
    await env.DELIVERIES.create({ id, params, retention: RETENTION });
  } catch (error) {
    // create() refuses a used id, and get() answers only for one that exists.
    await env.DELIVERIES.get(id).catch(() => {
      throw error;
    });
  }
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    if (!authorized(request, env)) return new Response(null, { status: 401 });
    if (new URL(request.url).pathname !== EMAILS_PATH)
      return new Response(null, { status: 404 });
    if (request.method !== "POST")
      return new Response(null, { status: 405, headers: { Allow: "POST" } });

    const key = request.headers.get(IDEMPOTENCY_HEADER);
    if (!key)
      return Response.json(
        { error: `${IDEMPOTENCY_HEADER} is required` },
        { status: 400 },
      );
    const email = OutboundEmailSchema.safeParse(
      await request.json().catch(() => null),
    );
    if (!email.success)
      return Response.json({ error: email.error.issues }, { status: 422 });

    const id = sha256(key).toString("hex");
    await startDelivery(env, id, email.data);
    return Response.json({ id }, { status: 202 });
  },
} satisfies ExportedHandler<Env>;
