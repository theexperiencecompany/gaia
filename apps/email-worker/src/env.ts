import type { CloudflareSendEmailBinding } from "@opencoredev/email-sdk/cloudflare";
import type { OutboundEmail } from "./message";

export interface Env {
  /** Cloudflare Email Sending. */
  EMAIL: CloudflareSendEmailBinding;
  /** One instance per email; its id is the dedupe key. */
  DELIVERIES: Workflow<OutboundEmail>;
  /** The API's EMAIL_WORKER_TOKEN (wrangler secret): lets the API in here, and this Worker's reports in there. */
  EMAIL_WORKER_TOKEN: string;
  /** The API's origin, e.g. https://api.heygaia.io (wrangler var). */
  API_ORIGIN: string;
}
