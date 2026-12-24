/** The built Worker in workerd with its real Workflows engine, against a fake Cloudflare Email Sending. */
import path from "node:path";
import type { UndeliveredEmailReport } from "@gaia/shared/api/generated";
import { build, type Plugin } from "esbuild";
import { Miniflare } from "miniflare";
import { unstable_readConfig } from "wrangler";
import type { OutboundEmail } from "../src/message";
import * as timing from "../src/timing";

export const TOKEN = "test-token"; // pragma: allowlist secret
const ROOT = path.resolve(import.meta.dirname, "..");
/** What ships: the tests run the Worker the way wrangler.jsonc deploys it. */
const CONFIG = unstable_readConfig({
  config: path.join(ROOT, "wrangler.jsonc"),
});
const [DELIVERIES] = CONFIG.workflows;

/** Real waits start at 30 seconds; failure.test.ts pins those, and here every wait is waitMs. */
const shortWaits = (waitMs: number): Plugin => ({
  name: "short-waits",
  setup({ onLoad }) {
    onLoad({ filter: /src\/timing\.ts$/ }, () => ({
      contents: Object.keys(timing)
        .map((name) => `export const ${name} = ${waitMs};`)
        .join("\n"),
    }));
  },
});

export async function bundleWorker(waitMs = 1): Promise<string> {
  const { outputFiles } = await build({
    entryPoints: [CONFIG.main ?? ""],
    bundle: true,
    format: "esm",
    platform: "node",
    conditions: ["workerd", "worker", "import"],
    external: ["cloudflare:*", "node:*"],
    write: false,
    plugins: [shortWaits(waitMs)],
  });
  return outputFiles[0].text;
}

/** Throws the way the send_email binding does: an Error with Cloudflare's code on it. */
const FAKE_EMAIL_BINDING = `
export default (env) => ({
  async send(message) {
    const response = await env.PROVIDER.fetch("http://provider/send", { method: "POST", body: JSON.stringify(message) });
    const { code, messageId } = await response.json();
    if (code === "UNCODED") throw new Error("Network connection lost.");
    if (code) throw Object.assign(new Error("Cloudflare refused: " + code), { code });
    return { messageId };
  },
});`;

export type SentMessage = {
  from: string | { email: string; name: string };
  to: string[];
  subject: string;
  html: string;
  replyTo?: string | { email: string; name: string };
  headers?: Record<string, string>;
};

export class Harness {
  /** Every call the Worker made to Cloudflare Email Sending, refused ones included. */
  readonly attempts: SentMessage[] = [];
  /** What GAIA was told about emails that will not be sent. */
  readonly reports: UndeliveredEmailReport[] = [];
  /** Codes the provider answers with, in order; once spent it accepts. */
  refusals: string[] = [];
  /** Statuses GAIA answers a report with, in order; once spent it accepts. */
  reportStatuses: number[] = [];
  /** How long Cloudflare takes to answer after it has taken the email. */
  answerDelayMs = 0;
  /** Refusals Cloudflare has answered. */
  refused = 0;
  private accepted = 0;
  private readonly worker: Miniflare;

  constructor(
    bundle: string,
    { state, token = TOKEN }: { state?: string; token?: string | null } = {},
  ) {
    this.worker = new Miniflare({
      workflowsPersist: state,
      workers: [
        {
          name: CONFIG.name ?? "",
          modules: true,
          script: bundle,
          compatibilityDate: CONFIG.compatibility_date,
          compatibilityFlags: CONFIG.compatibility_flags,
          bindings: {
            ...(CONFIG.vars as Record<string, string>),
            ...(token === null ? {} : { EMAIL_WORKER_TOKEN: token }),
          },
          wrappedBindings: { EMAIL: "fake-email" },
          workflows: {
            [DELIVERIES.binding]: {
              name: DELIVERIES.name,
              className: DELIVERIES.class_name,
            },
          },
          outboundService: (request: Request) => this.answerReport(request),
        },
        {
          name: "fake-email",
          modules: true,
          script: FAKE_EMAIL_BINDING,
          serviceBindings: {
            PROVIDER: async (request: { json(): Promise<unknown> }) => {
              this.attempts.push((await request.json()) as SentMessage);
              const code = this.refusals.shift();
              await new Promise((done) => setTimeout(done, this.answerDelayMs));
              if (code) this.refused++;
              return Response.json(
                code ? { code } : { messageId: `cf-${++this.accepted}` },
              ) as never;
            },
          },
        },
      ],
    });
  }

  /** GAIA's side of a report; anything else leaving the Worker is a bug. */
  private async answerReport(request: Request) {
    const expected = `${CONFIG.vars.API_ORIGIN}/api/v1/webhook/email/undelivered`;
    if (request.url !== expected)
      throw new Error(`unexpected request to ${request.url}`);
    const authorized =
      request.headers.get("Authorization") === `Bearer ${TOKEN}`;
    const status = authorized ? (this.reportStatuses.shift() ?? 202) : 401;
    if (status === 202)
      this.reports.push((await request.json()) as UndeliveredEmailReport);
    return Response.json({}, { status }) as never;
  }

  reset(): void {
    this.attempts.length = 0;
    this.reports.length = 0;
    this.refusals = [];
    this.reportStatuses = [];
  }

  post(
    body: unknown,
    { key, token = TOKEN }: { key?: string; token?: string } = {},
  ) {
    return this.worker.dispatchFetch("http://email-worker/emails", {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`,
        ...(key ? { "Idempotency-Key": key } : {}),
      },
      body: typeof body === "string" ? body : JSON.stringify(body),
    });
  }

  fetch(pathname: string, method: string) {
    return this.worker.dispatchFetch(`http://email-worker${pathname}`, {
      method,
      headers: { Authorization: `Bearer ${TOKEN}` },
    });
  }

  async deliver(email: OutboundEmail, key: string) {
    const response = await this.post(email, { key });
    return (await response.json()) as { id: string };
  }

  private async status(id: string): Promise<InstanceStatus> {
    const { DELIVERIES } = await this.worker.getBindings<{
      DELIVERIES: Workflow;
    }>(CONFIG.name);
    return (await DELIVERIES.get(id)).status();
  }

  /** The delivery once it has ended, however it ended. */
  async ended(id: string): Promise<InstanceStatus> {
    for (let polls = 0; polls < 400; polls++) {
      const status = await this.status(id);
      if (["complete", "errored", "terminated"].includes(status.status))
        return status;
      await new Promise((resolve) => setTimeout(resolve, 25));
    }
    throw new Error(`delivery ${id} never ended`);
  }

  dispose() {
    return this.worker.dispose();
  }
}
