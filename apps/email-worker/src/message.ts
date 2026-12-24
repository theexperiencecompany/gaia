import type { EmailMessage } from "@opencoredev/email-sdk";
import { z } from "zod";

/** What the API posts: its EmailMessage model, without the idempotency key (a header). */
export const OutboundEmailSchema = z.strictObject({
  sender: z.string().min(1),
  to: z.array(z.string().min(1)).min(1),
  subject: z.string().min(1),
  html: z.string().min(1),
  reply_to: z.string().min(1).optional(),
  headers: z.record(z.string(), z.string()).optional(),
});

export type OutboundEmail = z.infer<typeof OutboundEmailSchema>;

export function toSdkMessage(email: OutboundEmail): EmailMessage {
  return {
    from: email.sender,
    to: email.to,
    subject: email.subject,
    html: email.html,
    replyTo: email.reply_to,
    headers: Object.entries(email.headers ?? {}).map(([name, value]) => ({
      name,
      value,
    })),
  };
}
