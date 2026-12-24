import {
  WorkflowEntrypoint,
  type WorkflowEvent,
  type WorkflowStep,
} from "cloudflare:workers";
import type { Env } from "./env";
import {
  classifyFailure,
  type Failure,
  RETRY_LIMIT,
  retryDelayMs,
} from "./failure";
import { createMailer } from "./mailer";
import { type OutboundEmail, toSdkMessage } from "./message";
import { reportUndelivered } from "./report";
import { REPORT_RETRY_MS } from "./timing";

type Sent = { outcome: "sent"; messageId: string | null };
type Attempt = Sent | Failure;

// Never retried by the engine, so a second run of one try means the first died part-way. Cloudflare
// cannot tell a repeat from a new email, so that try's outcome is unknown and a person is told.
const ONCE = { retries: { limit: 0, delay: 0 } };
const INTERRUPTED: Failure = {
  outcome: "failed",
  code: "interrupted",
  detail: "The Worker stopped while sending, so the email may have gone out.",
};
/** About four hours, so a report outlives an API deploy or outage. */
const REPORT_RETRIES = {
  retries: { limit: 8, delay: REPORT_RETRY_MS, backoff: "exponential" },
} as const;
const REPORT_DETAIL_MAX = 500;

/** Sends one email at most once, waiting out what passes with time and reporting what never will. */
export class EmailDelivery extends WorkflowEntrypoint<Env, OutboundEmail> {
  override async run(
    event: Readonly<WorkflowEvent<OutboundEmail>>,
    step: WorkflowStep,
  ): Promise<Attempt> {
    const result = await this.deliver(event.payload, step);
    if (result.outcome === "sent" || result.outcome === "suppressed")
      return result;

    const { code, detail } = result;
    const deliveryId = event.instanceId;
    // Logged first and thrown last, so the reason survives a report that never lands.
    console.error({ event: "email.undelivered", deliveryId, code, detail });
    await step
      .do("report", REPORT_RETRIES, () =>
        reportUndelivered(this.env, {
          delivery_id: deliveryId,
          code,
          detail: detail.slice(0, REPORT_DETAIL_MAX),
        }),
      )
      .catch((error: unknown) =>
        console.error({ event: "email.report_failed", deliveryId, error }),
      );
    throw new Error(`${code}: ${detail}`);
  }

  private async deliver(
    email: OutboundEmail,
    step: WorkflowStep,
  ): Promise<Attempt> {
    for (let attempt = 1; ; attempt++) {
      const result = await step
        .do(
          `send ${attempt}`,
          ONCE,
          async (ctx): Promise<Attempt> =>
            ctx.attempt > 1 ? INTERRUPTED : this.send(email),
        )
        .catch(classifyFailure);
      if (result.outcome !== "try-later" || attempt > RETRY_LIMIT)
        return result;
      console.warn({ event: "email.waiting", attempt, code: result.code });
      await step.sleep(`wait ${attempt}`, retryDelayMs(attempt));
    }
  }

  /** One try. A refusal is a result, not an error, so only a lost outcome fails the step. */
  private async send(email: OutboundEmail): Promise<Attempt> {
    try {
      const { id } = await createMailer(this.env).send(toSdkMessage(email));
      return { outcome: "sent", messageId: id ?? null };
    } catch (error) {
      return classifyFailure(error);
    }
  }
}
