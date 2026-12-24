import type { CloudflareSendEmailBinding } from "@opencoredev/email-sdk/cloudflare";
import type { OutboundEmail } from "./message";

export interface Env {
  /** Cloudflare Email Sending. */
  EMAIL: CloudflareSendEmailBinding;
  /** One instance per email; its id is the dedupe key. */
  DELIVERIES: Workflow<OutboundEmail>;
  /** The API's EMAIL_WORKER_TOKEN (wrangler secret). */
  EMAIL_WORKER_TOKEN: string;
  /** Where an email that will never be sent is reported (wrangler secret). */
  SLACK_WEBHOOK_URL: string;
}
