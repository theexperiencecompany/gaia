/** The built Worker in workerd with its real Workflows engine, against a fake Cloudflare Email Sending. */
import { readFileSync } from "node:fs";
import path from "node:path";
import { build, type Plugin } from "esbuild";
import { Miniflare } from "miniflare";
import type { OutboundEmail } from "../src/message";

export const TOKEN = "test-token"; // pragma: allowlist secret
const ROOT = path.resolve(import.meta.dirname, "..");
const SLACK_HOST = "slack.test";
const REAL_DELAYS = ["FIRST_DELAY_MS = 30_000", "MAX_DELAY_MS = 3_600_000"];

/** Real delays start at 30 seconds; failure.test.ts pins those, and here every wait is waitMs. */
const waitsOf = (waitMs: number): Plugin => ({
  name: "short-waits",
  setup({ onLoad }) {
    onLoad({ filter: /src\/failure\.ts$/ }, (args) => {
      let contents = readFileSync(args.path, "utf8");
      for (const delay of REAL_DELAYS) {
        if (!contents.includes(delay))
          throw new Error(`no ${delay} to shorten`);
        contents = contents.replace(
          delay,
          delay.replace(/[\d_]+$/, String(waitMs)),
        );
      }
      return { contents, loader: "ts" };
    });
  },
});

export async function bundleWorker(waitMs = 1): Promise<string> {
  const { outputFiles } = await build({
    entryPoints: [path.join(ROOT, "src/index.ts")],
    bundle: true,
    format: "esm",
    platform: "node",
    conditions: ["workerd", "worker", "import"],
    external: ["cloudflare:*", "node:*"],
    write: false,
    plugins: [waitsOf(waitMs)],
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
  readonly alerts: string[] = [];
  /** Codes the provider answers with, in order; once spent it accepts. */
  refusals: string[] = [];
  /** Statuses Slack answers with, in order; once spent it accepts. */
  slackStatuses: number[] = [];
  /** How long Cloudflare takes to answer after it has taken the email. */
  answerDelayMs = 0;
  /** Refusals Cloudflare has answered. */
  refused = 0;
  private accepted = 0;
  private readonly worker: Miniflare;

  constructor(bundle: string, persistTo?: string) {
    this.worker = new Miniflare({
      workflowsPersist: persistTo,
      workers: [
        {
          name: "gaia-email",
          modules: true,
          script: bundle,
          compatibilityDate: "2026-02-24",
          compatibilityFlags: ["nodejs_compat", "global_fetch_strictly_public"],
          bindings: {
            EMAIL_WORKER_TOKEN: TOKEN,
            SLACK_WEBHOOK_URL: `https://${SLACK_HOST}/hook`,
          },
          wrappedBindings: { EMAIL: "fake-email" },
          workflows: {
            DELIVERIES: {
              name: "gaia-email-delivery",
              className: "EmailDelivery",
            },
          },
          outboundService: async (request: Request) => {
            if (new URL(request.url).hostname !== SLACK_HOST)
              throw new Error(`unexpected request to ${request.url}`);
            const status = this.slackStatuses.shift() ?? 200;
            if (status === 200) {
              const { text } = (await request.json()) as { text: string };
              this.alerts.push(text);
            }
            return Response.json({}, { status }) as never;
          },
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

  reset(): void {
    this.attempts.length = 0;
    this.alerts.length = 0;
    this.refusals = [];
    this.slackStatuses = [];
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
    }>("gaia-email");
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
