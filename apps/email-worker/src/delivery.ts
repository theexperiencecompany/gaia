import {
  WorkflowEntrypoint,
  type WorkflowEvent,
  type WorkflowStep,
} from "cloudflare:workers";
import { alertUndelivered } from "./alert";
import type { Env } from "./env";
import {
  classifyFailure,
  type Failure,
  RETRY_LIMIT,
  retryDelayMs,
} from "./failure";
import { createMailer } from "./mailer";
import { type OutboundEmail, toSdkMessage } from "./message";

/** One try's result; detail is Cloudflare's message id once sent, its refusal otherwise. */
type Attempt = Failure | { outcome: "sent"; detail: string };

// Never retried by the engine, so a second run of one try means the first died part-way. Cloudflare
// cannot tell a repeat from a new email, so that try's outcome is unknown and a person is told.
const ONCE = { retries: { limit: 0, delay: 0 } };
const INTERRUPTED: Attempt = {
  outcome: "failed",
  detail: "interrupted while sending, so it may have gone out",
};

/** Sends one email at most once, waiting out what passes with time and reporting what never will. */
export class EmailDelivery extends WorkflowEntrypoint<Env, OutboundEmail> {
  override async run(
    event: Readonly<WorkflowEvent<OutboundEmail>>,
    step: WorkflowStep,
  ): Promise<Attempt> {
    const email = event.payload;
    try {
      return await this.deliver(email, step);
    } catch (error) {
      const reason = error instanceof Error ? error.message : String(error);
      await step.do("alert", () =>
        alertUndelivered(this.env, email, event.instanceId, reason),
      );
      throw error;
    }
  }

  private async deliver(
    email: OutboundEmail,
    step: WorkflowStep,
  ): Promise<Attempt> {
    for (let attempt = 1; ; attempt++) {
      const result = await step.do(`send ${attempt}`, ONCE, async (ctx) =>
        ctx.attempt > 1 ? INTERRUPTED : this.send(email),
      );
      const waiting = result.outcome === "try-later" && attempt <= RETRY_LIMIT;
      if (!waiting) {
        if (result.outcome === "sent" || result.outcome === "suppressed")
          return result;
        throw new Error(result.detail);
      }
      await step.sleep(`wait ${attempt}`, retryDelayMs(attempt));
    }
  }

  /** One try. A refusal is a result, not an error, so only a lost outcome fails the step. */
  private async send(email: OutboundEmail): Promise<Attempt> {
    try {
      const { id } = await createMailer(this.env).send(toSdkMessage(email));
      return { outcome: "sent", detail: id ?? "" };
    } catch (error) {
      const failure = classifyFailure(error);
      console.warn({ event: "email.refused", ...failure });
      return failure;
    }
  }
}
